"""In-place plan edits, history, and Undo (docs/data.md#plan-history, docs/library.md#editing).

Dated plans, saved plans, and drafts edit the same way. `apply_edit` runs one edit in one
transaction: it locks the plan row, checks the revision the caller read, stores a PlanChange with
a before-snapshot of the plan's meals and cook days, applies the edit, bumps the revision, and
recalculates. A dated plan rebuilds its batches, prep tasks, and shopping lines, keeping checks on
the rows that still exist (docs/decisions.md#principles). A saved plan or draft saves no batches,
so it is only validated. `undo` restores the latest snapshot, deletes that change, and bumps the
revision too, so undoing twice steps back twice.

Every lookup goes through the actor's household: another household's plan, meal, recipe, or eater
raises that model's `DoesNotExist` (a 404 in views) and nothing changes. Editing a dated plan never
touches its source saved plan.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import DataError, transaction
from django.db.models import Max, Q

from accounts.models import Household, HouseholdMember
from accounts.scoping import StaleRevision, acting_households
from catalog.models import RecipeVersion
from planning.models import (
    ChangeSource,
    Meal,
    MealPlan,
    MealSlot,
    PlanChange,
    PlanState,
    PlanTemplate,
    PrepKind,
    PrepTask,
    ShoppingItem,
    TemplateMeal,
)
from planning.services.batches import (
    Day,
    PlanValidationError,
    PlanView,
    _day_label,
    compute_batches,
)
from planning.services.prep import _update_states, rebuild_prep
from planning.services.shopping import rebuild_shopping

type Plan = MealPlan | PlanTemplate

_STORED = Decimal("0.001")  # the three decimal places of a stored amount
_SERVINGS = Meal._meta.get_field("servings_override")
_MAX_SERVINGS = Decimal(10) ** (_SERVINGS.max_digits - _SERVINGS.decimal_places) - _STORED


class EditError(ValueError):
    """An edit that can't be made as asked, such as a day outside the plan."""


class NothingToUndo(EditError):
    """The plan has no changes left to undo."""

    def __init__(self):
        super().__init__("Nothing to undo.")


@dataclass(frozen=True)
class Actor:
    """Who is editing. `user` scopes every lookup to their household.

    `source` is a ChangeSource value. `run` is the AI run making the change, if any. `agent` is the
    connected agent's name for `connected_agent` edits (docs/ai.md#mcp-server). `system` marks a
    scheduled write (the rotation) recorded as the household's Owner: it reaches the household
    the Owner owns even while they are a member elsewhere, and skips the role check.
    """

    user: object
    source: str
    run: object | None = None
    agent: str | None = None
    system: bool = False

    def households(self):
        """The household ids this actor may edit, as a subquery."""
        if self.system:
            return Household.objects.filter(owner=self.user).values("pk")
        return acting_households(self.user)

    def __post_init__(self):
        if self.source not in ChangeSource.values:
            raise ValueError(f"Unknown change source: {self.source!r}")
        if self.source == ChangeSource.CONNECTED_AGENT and not self.agent:
            raise ValueError("A connected agent's change needs its name.")


# Ops. Ids may be given as ids or model instances. A dated plan's days are dates; a saved plan's
# or draft's days are relative days 0-6.


@dataclass(frozen=True)
class ChangeRecipe:
    meal: object
    recipe_version: object


@dataclass(frozen=True)
class ChangeServings:
    """`servings=None` goes back to the eaters' portion sizes."""

    meal: object
    servings: object | None


@dataclass(frozen=True)
class ChangeEaters:
    meal: object
    eaters: tuple = ()


@dataclass(frozen=True)
class MoveMeal:
    """Move a meal to another day and slot. It goes last among that slot's meals."""

    meal: object
    day: Day
    slot: str


@dataclass(frozen=True)
class AddMeal:
    recipe_version: object
    day: Day
    slot: str
    eaters: tuple = ()
    servings: object | None = None


@dataclass(frozen=True)
class DeleteMeal:
    meal: object


@dataclass(frozen=True)
class AddCookDay:
    """Add a cook day: meals after it draw from new batches cooked that day."""

    day: Day


type Op = (
    ChangeRecipe | ChangeServings | ChangeEaters | MoveMeal | AddMeal | DeleteMeal | AddCookDay
)


def _pk(value) -> int:
    return getattr(value, "pk", value)


@dataclass
class _Target:
    """The locked plan row and how to read and write its meals and days."""

    plan: Plan
    dated: bool = field(init=False)

    def __post_init__(self):
        self.dated = isinstance(self.plan, MealPlan)

    @property
    def household_id(self) -> int:
        return self.plan.household_id

    @property
    def meal_model(self) -> type[Meal] | type[TemplateMeal]:
        return Meal if self.dated else TemplateMeal

    @property
    def meals(self):
        return self.plan.meals

    @property
    def cook_days(self) -> list[Day]:
        return list(self.plan.cook_dates if self.dated else self.plan.cook_days)

    @cook_days.setter
    def cook_days(self, days: list[Day]) -> None:
        setattr(self.plan, "cook_dates" if self.dated else "cook_days", sorted(days))

    def meal_day(self, meal: Meal | TemplateMeal) -> Day:
        return meal.date if self.dated else meal.day

    def set_meal_day(self, meal: Meal | TemplateMeal, day: Day) -> None:
        setattr(meal, "date" if self.dated else "day", day)

    def day_field(self) -> str:
        return "date" if self.dated else "day"

    def check_day(self, day: Day) -> Day:
        plan = self.plan
        if self.dated:
            if not isinstance(day, datetime.date) or isinstance(day, datetime.datetime):
                raise EditError("Pick a date.")
            if not plan.start_date <= day <= plan.end_date:
                raise EditError("Pick a day inside the plan.")
        else:
            if not isinstance(day, int) or isinstance(day, bool):
                raise EditError("Pick a plan day.")
            if not 0 <= day < plan.days:
                raise EditError("Pick a day inside the plan.")
        return day

    def day_to_json(self, day: Day):
        return day.isoformat() if self.dated else day

    def day_from_json(self, value) -> Day:
        return datetime.date.fromisoformat(value) if self.dated else value


def _lock(plan: Plan, user) -> _Target:
    """The plan row, locked, if it belongs to `user`'s household. Else `DoesNotExist`."""
    model = type(plan)
    if user is None or not getattr(user, "is_authenticated", False):
        raise model.DoesNotExist("Plan not found.")
    row = (
        model.objects.select_for_update()
        .filter(pk=plan.pk, household__in=acting_households(user))
        .first()
    )
    if row is None:
        raise model.DoesNotExist("Plan not found.")
    if isinstance(row, MealPlan) and row.state == PlanState.REMOVED:
        raise EditError("This plan was removed.")
    return _Target(row)


def _revision(value) -> int:
    """The revision the caller read: an int, or digits from a form or a tool call ("3")."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())
    raise EditError(f"Not a plan revision: {value!r}")


def _check_revision(target: _Target, revision) -> None:
    """Raise `StaleRevision` unless the locked plan is still at `revision`.

    `current` on the error is the plan's revision now, so an agent can re-read and retry.
    """
    if _revision(revision) != target.plan.revision:
        error = StaleRevision("Plan changed, reload.")
        error.current = target.plan.revision
        raise error


def snapshot(plan: Plan) -> dict:
    """The plan's meals and cook days as JSON, for a PlanChange's `before`.

    Dated plans store ISO dates; saved plans and drafts store relative days. A dated plan also
    stores its shopping checks and edited amounts and its checked prep tasks, so Undo can put
    them back on the lines and tasks it recreates.
    """
    target = _Target(plan)
    rows = target.meals.prefetch_related("eaters").order_by("id")
    data = {
        "cook_days": [target.day_to_json(day) for day in sorted(target.cook_days)],
        "meals": [
            {
                "id": row.pk,
                "recipe_version": row.recipe_version_id,
                "day": target.day_to_json(target.meal_day(row)),
                "slot": row.slot,
                "slot_index": row.slot_index,
                "eaters": sorted(eater.pk for eater in row.eaters.all()),
                "servings_override": (
                    None if row.servings_override is None else str(row.servings_override)
                ),
            }
            for row in rows
        ],
    }
    if target.dated:
        data["shopping"] = [
            [
                row.cook_date.isoformat(),
                row.ingredient_id,
                row.unit_dimension,
                row.checked,
                None if row.user_amount is None else str(row.user_amount),
            ]
            for row in plan.shopping_items.filter(
                Q(checked=True) | Q(user_amount__isnull=False)
            ).order_by("id")
        ]
        data["prep"] = sorted(
            [kind, version, date.isoformat(), target_id]
            for kind, version, date, target_id in map(_prep_key, _tasks(plan).filter(checked=True))
        )
    return data


def _tasks(plan: MealPlan):
    return PrepTask.objects.filter(batch__plan=plan).select_related("batch")


def _prep_key(task: PrepTask) -> tuple:
    target = task.step_id if task.kind == PrepKind.STEP else task.meal_id
    return (task.kind, task.batch.recipe_version_id, task.batch.cook_date, target)


def _shopping_keys(plan: MealPlan) -> set[tuple]:
    return set(plan.shopping_items.values_list("cook_date", "ingredient_id", "unit_dimension"))


def _prep_keys(plan: MealPlan) -> set[tuple]:
    return {_prep_key(task) for task in _tasks(plan)}


def _restore_marks(plan: MealPlan, before: dict, shopping: set, prep: set) -> None:
    """Put `before`'s checks and edited amounts back on lines and tasks Undo recreated.

    `shopping` and `prep` are the keys that existed before Undo's rebuild; those rows kept their
    own state, so later checks aren't overwritten.
    """
    marks = {
        (datetime.date.fromisoformat(date), ingredient, dimension): (checked, amount)
        for date, ingredient, dimension, checked, amount in before.get("shopping", ())
    }
    rows = []
    for row in plan.shopping_items.all():
        key = (row.cook_date, row.ingredient_id, row.unit_dimension)
        if key in shopping or key not in marks:
            continue
        checked, amount = marks[key]
        row.checked = checked
        row.user_amount = None if amount is None else Decimal(amount)
        rows.append(row)
    ShoppingItem.objects.bulk_update(rows, ["checked", "user_amount"])

    checked = {
        (kind, version, datetime.date.fromisoformat(date), target_id)
        for kind, version, date, target_id in before.get("prep", ())
    }
    tasks = [
        task for task in _tasks(plan) if _prep_key(task) in checked and _prep_key(task) not in prep
    ]
    for task in tasks:
        task.checked = True
    PrepTask.objects.bulk_update(tasks, ["checked"])
    if tasks:
        steps = PrepTask.objects.filter(batch__plan=plan, kind=PrepKind.STEP)
        _update_states(plan.batches.all(), steps)


def _meal(target: _Target, meal) -> Meal | TemplateMeal:
    return target.meals.select_related("recipe_version").get(pk=_pk(meal))


def _version(target: _Target, version) -> RecipeVersion:
    row = (
        RecipeVersion.objects.filter(
            Q(household__isnull=True) | Q(household_id=target.household_id)
        )
        .select_related("recipe")
        .get(pk=_pk(version))
    )
    if not row.sealed:
        raise EditError(f"{row.title} isn't finished yet.")
    return row


def _eaters(target: _Target, eaters) -> list[HouseholdMember]:
    ids = {_pk(eater) for eater in eaters}
    rows = list(HouseholdMember.objects.filter(household_id=target.household_id, pk__in=ids))
    if len(rows) != len(ids):
        raise HouseholdMember.DoesNotExist("Eater not found.")
    return rows


def _servings(value) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise EditError(f"Not a number of servings: {value!r}")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise EditError(f"Not a number of servings: {value!r}") from exc
    if not amount.is_finite():
        raise EditError(f"Not a number of servings: {value!r}")
    # Check the size before rounding: a huge number can't be rounded to three places.
    if amount > _MAX_SERVINGS:
        raise EditError("That's too many servings.")
    if amount > 0:
        amount = amount.quantize(_STORED, rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise EditError("Enter servings of at least 0.001.")
    return amount


def _slot(value: str) -> str:
    if value not in MealSlot.values:
        raise EditError(f"Unknown meal slot: {value!r}")
    return value


def _next_index(target: _Target, day: Day, slot: str, exclude: int | None = None) -> int:
    rows = target.meals.filter(**{target.day_field(): day, "slot": slot}).exclude(pk=exclude)
    top = rows.aggregate(top=Max("slot_index"))["top"]
    return 0 if top is None else top + 1


def _where(target: _Target, day: Day, slot: str) -> str:
    return f"{_day_label(day)} {MealSlot(slot).label.lower()}"


def _drop_unused_cook_day(target: _Target, day: Day) -> None:
    """After a dated plan's meal on `day` is deleted, drop the cook day it drew from when no meal
    left draws from it, so the calendar, Prep, and Shopping don't keep an empty cook day.

    Each meal draws from the latest cook day on or before it, so no other meal's cook day moves.
    A plan with no meals left keeps its cook days. Undo puts the cook day back from the snapshot.
    """
    days = sorted(target.cook_days)
    drawn = [cook for cook in days if cook <= day]
    if not drawn:
        return
    cook = drawn[-1]
    later = [other for other in days if other > cook]
    until = later[0] if later else None
    rows = target.meals.filter(date__gte=cook)
    if until is not None:
        rows = rows.filter(date__lt=until)
    if not rows.exists() and target.meals.exists():
        target.cook_days = [other for other in days if other != cook]


def _apply(target: _Target, op: Op) -> str:
    """Make the edit on the locked plan and return its History summary."""
    match op:
        case ChangeRecipe():
            meal = _meal(target, op.meal)
            version = _version(target, op.recipe_version)
            before = meal.recipe_version.title
            meal.recipe_version = version
            meal.save(update_fields=["recipe_version"])
            where = _where(target, target.meal_day(meal), meal.slot)
            return f"Changed {where} from {before} to {version.title}"
        case ChangeServings():
            meal = _meal(target, op.meal)
            meal.servings_override = _servings(op.servings)
            meal.save(update_fields=["servings_override"])
            where = _where(target, target.meal_day(meal), meal.slot)
            if meal.servings_override is None:
                return f"Set {where} servings from its eaters"
            return f"Set {where} to {meal.servings_override.normalize():f} servings"
        case ChangeEaters():
            meal = _meal(target, op.meal)
            eaters = _eaters(target, op.eaters)
            meal.eaters.set(eaters)
            names = ", ".join(sorted(eater.name for eater in eaters)) or "no one"
            return f"Changed who eats {_where(target, target.meal_day(meal), meal.slot)}: {names}"
        case MoveMeal():
            meal = _meal(target, op.meal)
            day, slot = target.check_day(op.day), _slot(op.slot)
            before = _where(target, target.meal_day(meal), meal.slot)
            target.set_meal_day(meal, day)
            meal.slot = slot
            meal.slot_index = _next_index(target, day, slot, exclude=meal.pk)
            meal.save(update_fields=[target.day_field(), "slot", "slot_index"])
            after = _where(target, day, slot)
            return f"Moved {meal.recipe_version.title} from {before} to {after}"
        case AddMeal():
            version = _version(target, op.recipe_version)
            day, slot = target.check_day(op.day), _slot(op.slot)
            eaters = _eaters(target, op.eaters)
            meal = target.meal_model(
                recipe_version=version,
                slot=slot,
                slot_index=_next_index(target, day, slot),
                servings_override=_servings(op.servings),
                **{target.day_field(): day},
            )
            if target.dated:
                meal.plan = target.plan
            else:
                meal.template = target.plan
            meal.save()
            meal.eaters.set(eaters)
            return f"Added {version.title} to {_where(target, day, slot)}"
        case DeleteMeal():
            meal = _meal(target, op.meal)
            day = target.meal_day(meal)
            where = _where(target, day, meal.slot)
            title = meal.recipe_version.title
            meal.delete()
            if target.dated:
                _drop_unused_cook_day(target, day)
            return f"Deleted {title} from {where}"
        case AddCookDay():
            day = target.check_day(op.day)
            days = target.cook_days
            if day in days:
                raise EditError(f"{_day_label(day)} is already a cook day.")
            target.cook_days = [*days, day]
            return f"Added a cook day on {_day_label(day)}"
    raise TypeError(f"Unknown edit: {op!r}")


def _restore(target: _Target, before: dict) -> None:
    """Put the plan's meals and cook days back as `before` recorded them.

    Meals keep their ids: rows still here are updated, deleted ones are recreated with their old
    id, and meals added since are deleted. Eaters removed from the household since are dropped.
    """
    meals = before["meals"]
    versions = RecipeVersion.objects.filter(
        Q(household__isnull=True) | Q(household_id=target.household_id),
        pk__in={meal["recipe_version"] for meal in meals},
    ).in_bulk()
    if len(versions) != len({meal["recipe_version"] for meal in meals}):
        raise EditError("Can't undo: a recipe in that change was deleted.")
    members = set(
        HouseholdMember.objects.filter(household_id=target.household_id).values_list(
            "pk", flat=True
        )
    )

    target.cook_days = [target.day_from_json(day) for day in before["cook_days"]]
    kept = {meal["id"] for meal in meals}
    target.meals.exclude(pk__in=kept).delete()
    rows = target.meals.in_bulk(kept)
    for data in meals:
        row = rows.get(data["id"])
        if row is None:
            row = target.meal_model(pk=data["id"])
            if target.dated:
                row.plan = target.plan
            else:
                row.template = target.plan
        row.recipe_version = versions[data["recipe_version"]]
        target.set_meal_day(row, target.day_from_json(data["day"]))
        row.slot = data["slot"]
        row.slot_index = data["slot_index"]
        override = data["servings_override"]
        row.servings_override = None if override is None else Decimal(override)
        row.save()
        row.eaters.set([pk for pk in data["eaters"] if pk in members])


def _finish(target: _Target, caller: Plan) -> None:
    """Bump the revision, save the plan row, and recalculate. Raises `PlanValidationError`."""
    plan = target.plan
    plan.revision += 1
    days_field = "cook_dates" if target.dated else "cook_days"
    plan.save(update_fields=["revision", days_field, "updated_at"])
    if target.dated:
        rebuild_prep(plan)  # batches, allocations, frozen flags, prep tasks
        rebuild_shopping(plan)
    else:
        _batches, errors = compute_batches(PlanView.from_template(plan))
        if errors:
            raise PlanValidationError(errors)
    caller.revision = plan.revision
    setattr(caller, days_field, getattr(plan, days_field))


def apply_edit(plan: Plan, op: Op, revision: int | str, actor: Actor) -> PlanChange:
    """Make one edit to a dated plan, saved plan, or draft, and return its PlanChange.

    `revision` is the plan revision the caller read, as an int or digits ("3"). Raises
    `StaleRevision` if the plan has moved on, `EditError` for an edit that can't be made,
    `PlanValidationError` if the plan would have errors (a meal before the first cook day, a meal
    with no servings), and `DoesNotExist` for anything outside the actor's household. Any of these
    changes nothing. On success `plan`'s revision and cook days are updated in place.
    """
    try:
        with transaction.atomic():
            target = _lock(plan, actor.user)
            _check_revision(target, revision)
            before = snapshot(target.plan)
            summary = _apply(target, op)
            change = PlanChange.objects.create(
                plan=target.plan if target.dated else None,
                template=None if target.dated else target.plan,
                actor=actor.user,
                source=actor.source,
                run=actor.run,  # the model refuses another household's run
                agent=actor.agent or "",
                summary=summary[: PlanChange._meta.get_field("summary").max_length],
                before=before,
            )
            _finish(target, plan)
            return change
    except DataError as exc:
        # A stored amount overflowed, such as a batch for a billion servings.
        raise EditError("That makes amounts too large to plan.") from exc


def undo(plan: Plan, revision: int | str, actor: Actor) -> PlanChange:
    """Restore the plan's latest snapshot and delete that change. Returns the deleted change.

    Bumps the revision like any edit, so pressing Undo again steps further back. Raises
    `NothingToUndo` when the history is empty, plus the errors `apply_edit` raises.
    """
    try:
        with transaction.atomic():
            target = _lock(plan, actor.user)
            _check_revision(target, revision)
            change = target.plan.changes.select_for_update().order_by("-id").first()
            if change is None:
                raise NothingToUndo()
            if target.dated:
                shopping, prep = _shopping_keys(target.plan), _prep_keys(target.plan)
            _restore(target, change.before)
            change.delete()
            _finish(target, plan)
            if target.dated:
                _restore_marks(target.plan, change.before, shopping, prep)
            return change
    except DataError as exc:
        # A stored amount overflowed, such as a batch for a billion servings.
        raise EditError("That makes amounts too large to plan.") from exc
