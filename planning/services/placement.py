"""Calendar placement and Remove (docs/library.md#calendar-placement, docs/library.md#editing).

`preview_placement` puts a saved plan, or one recipe in one meal slot, on dates without saving
anything: the dated meals, their warnings, and the clashes with meals already on the calendar.
`apply_placement` takes the preview and a choice per clash and creates a dated plan with its own
batches, prep tasks, and shopping lines (docs/data.md#saved-patterns-vs-dated-instances).

- A recipe placed on its own becomes a hidden 1-day saved plan with one meal, so recipes and
  plans share one placement path.
- Clashes are checked per date, meal slot, and slot index across the household's dated plans that
  aren't removed. Keep existing drops the new meal; Replace deletes the old meal from its plan as
  a `calendar_clash` change, with the placing actor's user and run, that Undo brings back; Keep
  both places the new meal beside the old one, and neither is renumbered.
- Apply runs in one transaction with the household row locked. It rechecks that the source still
  belongs to the household, and that the source and the clashes are what the preview showed;
  if not it raises `StaleRevision` and nothing changes. A repeated submit with the same
  `placement_key` returns the plan the first one made, unless it was removed or differs.

`remove_plan` takes a dated plan off the calendar with its batches, prep, and shopping lines. Its
meals and history stay, and History records who removed it.

`remove_meal` takes one meal off the Planner (#195). Its plan's other meals and dates, and the
saved plan or recipe it came from, stay. A meal with others in its plan is a normal `DeleteMeal`
edit: batches it shared keep feeding the other meals, a cook day nothing draws from anymore goes,
and shopping is rebuilt. A plan's last meal (a recipe placed on its own) takes the whole plan off
the calendar instead, so no empty plan, cook day, or shopping lines are left; `restore_plan`
undoes that.
"""

from __future__ import annotations

import datetime
import uuid
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from django.db import transaction

from accounts.models import Household
from accounts.scoping import StaleRevision
from catalog.models import Recipe, RecipeVersion
from planning.models import (
    ChangeSource,
    Meal,
    MealPlan,
    MealSlot,
    PlanChange,
    PlanState,
    PlanTemplate,
    TemplateMeal,
)
from planning.services.batches import (
    PlanValidationError,
    PlanView,
    ViewMeal,
    _day_label,
    compute_batches,
)
from planning.services.edits import (
    Actor,
    DeleteMeal,
    EditError,
    _check_revision,
    _lock,
    _restore_marks,
    _Target,
    apply_edit,
    snapshot,
)
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from planning.services.warnings import PlanWarning, plan_warnings

REMOVED_SUMMARY = "Removed from the calendar"  # remove_plan's History line
# remove_meal's History line when it takes a plan's last meal off. Only this one can be undone.
PLANNER_REMOVED_SUMMARY = "Removed from the planner"
# A rotation skip's History line (#199). Don't skip undoes only this one.
SKIPPED_SUMMARY = "Skipped on your rotation"

# Clash choices.
KEEP_EXISTING = "keep_existing"
REPLACE = "replace"
KEEP_BOTH = "keep_both"
CHOICES = (KEEP_EXISTING, REPLACE, KEEP_BOTH)

_NAME = MealPlan._meta.get_field("name").max_length
_SUMMARY = PlanChange._meta.get_field("summary").max_length

type Source = PlanTemplate | Recipe | RecipeVersion


class PlacementError(EditError):
    """A placement that can't be made as asked, such as a draft or a missing clash choice."""


@dataclass(frozen=True, eq=False)
class Clash:
    """New meals and the meals already in the same date, meal slot, and slot index.

    `existing` are Meal rows in the household's other dated plans. `key` names the clash in
    `apply_placement`'s choices.
    """

    date: datetime.date
    slot: str
    slot_index: int
    new: tuple[ViewMeal, ...]
    existing: tuple[Meal, ...]

    @property
    def key(self) -> str:
        return _key(self.date, self.slot, self.slot_index)


@dataclass(frozen=True, eq=False)
class Preview:
    """What placing `source` from `start` would do. Nothing is saved.

    `meals` are the dated meals (days are dates; `row` is None). `revision` is the saved plan's
    revision the preview read, or None for a recipe. `placement_key` marks this placement, so a
    form that posts it twice places once.
    """

    household: Household
    source: Source
    start: datetime.date
    slot: str | None
    name: str
    days: int
    cook_dates: tuple[datetime.date, ...]
    meals: tuple[ViewMeal, ...]
    warnings: list[PlanWarning]
    clashes: tuple[Clash, ...]
    revision: int | None
    recipe_version: RecipeVersion | None
    placement_key: uuid.UUID


def _key(date: datetime.date, slot: str, slot_index: int) -> str:
    return f"{date.isoformat()}/{slot}/{slot_index}"


@dataclass(frozen=True)
class _Basis:
    """The source as read now, dated: what a preview shows and an apply rechecks."""

    view: PlanView
    name: str
    days: int
    template: PlanTemplate | None
    version: RecipeVersion | None
    clashes: tuple[Clash, ...]

    @property
    def revision(self) -> int | None:
        return self.template.revision if self.version is None else None


def _check_household(household) -> Household:
    if not isinstance(household, Household) or household.pk is None:
        raise Household.DoesNotExist("Household not found.")
    return household


def _check_start(start) -> datetime.date:
    if not isinstance(start, datetime.date) or isinstance(start, datetime.datetime):
        raise PlacementError("Pick a start date.")
    return start


def _template(household: Household, template: PlanTemplate, lock: bool) -> PlanTemplate:
    rows = PlanTemplate.objects.filter(pk=template.pk, household=household)
    row = (rows.select_for_update() if lock else rows).first()
    if row is None:
        raise PlanTemplate.DoesNotExist("Plan not found.")
    if row.is_draft:
        raise PlacementError("Save the plan before placing it.")
    return row


def _recipe_version(household: Household, source: Recipe | RecipeVersion) -> RecipeVersion:
    if isinstance(source, Recipe):
        recipe = Recipe.objects.visible_to(household).filter(pk=source.pk).first()
        if recipe is None:
            raise Recipe.DoesNotExist("Recipe not found.")
        version = recipe.current_version_for(household)
        if version is None:
            raise PlacementError("This recipe isn't finished yet.")
    else:
        version = RecipeVersion.objects.visible_to(household).filter(pk=source.pk).first()
        if version is None:
            raise RecipeVersion.DoesNotExist("Recipe not found.")
    if not version.sealed:
        raise PlacementError(f"{version.title} isn't finished yet.")
    return RecipeVersion.objects.select_related("recipe").get(pk=version.pk)


def _clashes(household: Household, meals: tuple[ViewMeal, ...]) -> tuple[Clash, ...]:
    """Each date, slot, and slot index where a new meal meets meals already placed."""
    new = defaultdict(list)
    for meal in meals:
        new[(meal.day, meal.slot, meal.slot_index)].append(meal)
    existing = defaultdict(list)
    rows = (
        Meal.objects.filter(plan__household=household, date__in={day for day, _, _ in new})
        .exclude(plan__state=PlanState.REMOVED)
        .select_related("plan", "recipe_version")
        .order_by("date", "slot", "slot_index", "id")
    )
    for row in rows:
        existing[(row.date, row.slot, row.slot_index)].append(row)
    return tuple(
        Clash(*key, new=tuple(new[key]), existing=tuple(existing[key]))
        for key in sorted(new)
        if key in existing
    )


def _basis(household, source, start, slot, lock: bool = False) -> _Basis:
    """Read the source inside `household` and date it from `start`. Raises for another
    household's source (`DoesNotExist`) or a placement that can't be made (`PlacementError`)."""
    household = _check_household(household)
    start = _check_start(start)
    if isinstance(source, PlanTemplate):
        if slot is not None:
            raise PlacementError("A saved plan keeps its own meal slots.")
        template = _template(household, source, lock)
        rows = template.meals.select_related("recipe_version__recipe").prefetch_related("eaters")
        meals = tuple(
            ViewMeal(
                recipe_version=row.recipe_version,
                day=start + datetime.timedelta(days=row.day),
                slot=row.slot,
                slot_index=row.slot_index,
                eaters=tuple(row.eaters.all()),
                servings_override=row.servings_override,
            )
            for row in rows
        )
        cook_days = tuple(
            start + datetime.timedelta(days=day) for day in sorted(template.cook_days)
        )
        name, days, version = template.name, template.days, None
    elif isinstance(source, Recipe | RecipeVersion):
        if slot not in MealSlot.values:
            raise PlacementError("Pick a meal slot.")
        template = None
        version = _recipe_version(household, source)
        meals = (
            ViewMeal(
                recipe_version=version,
                day=start,
                slot=slot,
                eaters=tuple(household.members.all()),
            ),
        )
        cook_days = (start,)
        name, days = version.title, 1
    else:
        raise TypeError(f"Can't place {source!r}: pick a saved plan or a recipe.")

    view = PlanView(household_id=household.pk, cook_days=cook_days, meals=meals)
    return _Basis(view, name[:_NAME], days, template, version, _clashes(household, meals))


def preview_placement(
    household: Household,
    source: Source,
    start: datetime.date,
    slot: str | None = None,
    *,
    placement_key: uuid.UUID | None = None,
) -> Preview:
    """Preview placing a saved plan from `start`, or a recipe on `start` in `slot`. Saves nothing.

    `source` is a PlanTemplate, Recipe (its current version for the household), or RecipeVersion.
    Pass the `placement_key` a form posted back to keep it across requests; else a new one is
    made. Raises `DoesNotExist` for anything outside `household`, `PlacementError` for a
    placement that can't be made, and `PlanValidationError` if the plan would have errors.
    """
    basis = _basis(household, source, start, slot)
    _batches, errors = compute_batches(basis.view)
    if errors:
        raise PlanValidationError(errors)
    return Preview(
        household=household,
        source=source,
        start=start,
        slot=slot,
        name=basis.name,
        days=basis.days,
        cook_dates=basis.view.cook_days,
        meals=basis.view.meals,
        warnings=plan_warnings(basis.view),
        clashes=basis.clashes,
        revision=basis.revision,
        recipe_version=basis.version,
        placement_key=placement_key or uuid.uuid4(),
    )


def _signature(clashes: tuple[Clash, ...]) -> dict[str, tuple[int, ...]]:
    return {clash.key: tuple(sorted(row.pk for row in clash.existing)) for clash in clashes}


def _check_fresh(preview: Preview, basis: _Basis) -> None:
    """Raise `StaleRevision` if the source or the clashes moved since the preview."""
    moved = (
        basis.revision != preview.revision
        or getattr(basis.version, "pk", None) != getattr(preview.recipe_version, "pk", None)
        or _signature(basis.clashes) != _signature(preview.clashes)
    )
    if moved:
        raise StaleRevision("Calendar changed, preview again.")


def _choices(clashes: tuple[Clash, ...], choices: Mapping[str, str] | None) -> dict[str, str]:
    choices = dict(choices or {})
    keys = {clash.key for clash in clashes}
    unknown = set(choices) - keys
    if unknown:
        raise PlacementError(f"No clash at {', '.join(sorted(unknown))}.")
    for clash in clashes:
        choice = choices.get(clash.key)
        if choice not in CHOICES:
            raise PlacementError("Choose what to do with each clash.")
    return choices


def _hidden_template(household: Household, version: RecipeVersion, meal: ViewMeal) -> PlanTemplate:
    """A new hidden 1-day saved plan with one meal, for placing one recipe."""
    template = PlanTemplate.objects.create(
        household=household,
        name=version.title[:_NAME],
        days=1,
        cook_days=[0],
        is_hidden=True,
    )
    row = TemplateMeal.objects.create(
        template=template, recipe_version=version, day=0, slot=meal.slot, slot_index=0
    )
    row.eaters.set(meal.eaters)
    return template


def _replace(clash: Clash, actor: Actor) -> None:
    """Delete the clash's old meals from their plans, each as an undoable calendar change.

    The change keeps source `calendar_clash` and records the actor's user, run, and agent.
    """
    clash_actor = Actor(actor.user, ChangeSource.CALENDAR_CLASH, run=actor.run, agent=actor.agent)
    where = f"{_day_label(clash.date)} {MealSlot(clash.slot).label.lower()}"
    new = ", ".join(meal.recipe_version.title for meal in clash.new)
    for row in clash.existing:
        plan = MealPlan.objects.get(pk=row.plan_id)
        change = apply_edit(plan, DeleteMeal(row.pk), plan.revision, clash_actor)
        summary = f"Replaced {row.recipe_version.title} on {where} with {new}"
        change.summary = summary[:_SUMMARY]
        change.save(update_fields=["summary"])


def _check_same(placed: MealPlan, preview: Preview) -> None:
    """A repeat submit returns `placed` only if it is still the placement the preview shows."""
    if placed.state == PlanState.REMOVED:
        raise PlacementError("That placement was removed. Preview it again.")
    template = placed.source_template
    if isinstance(preview.source, PlanTemplate):
        same = template is not None and template.pk == preview.source.pk
    else:
        same = (
            template is not None
            and template.is_hidden
            and template.meals.filter(
                recipe_version=preview.recipe_version, slot=preview.slot
            ).exists()
        )
    if not same or placed.start_date != preview.start:
        raise PlacementError("That form was already used for another placement. Preview it again.")


def apply_placement(preview: Preview, choices: Mapping[str, str] | None, actor: Actor) -> MealPlan:
    """Create the dated plan a preview shows and return it.

    `choices` maps each clash's `key` to `keep_existing`, `replace`, or `keep_both`. `actor` is
    who is placing: the preview's household must be theirs, and a Replace records their user and
    run. Raises `DoesNotExist` for another household, `StaleRevision` if the source or the clashes
    changed since the preview, `PlacementError` for a missing choice or when nothing is left to
    place, plus what `preview_placement` raises. Any of these changes nothing. A second call with
    the same `placement_key` returns the first plan, unless that plan was removed or is a
    different placement (`PlacementError`).
    """
    user = actor.user
    if user is None or not getattr(user, "is_authenticated", False):
        raise Household.DoesNotExist("Household not found.")
    with transaction.atomic():
        household = _check_household(preview.household)
        household = (
            Household.objects.select_for_update()
            .filter(pk=household.pk, pk__in=actor.households())
            .first()
        )
        if household is None:
            raise Household.DoesNotExist("Household not found.")
        placed = (
            MealPlan.objects.filter(household=household, placement_key=preview.placement_key)
            .select_related("source_template")
            .first()
        )
        if placed is not None:
            _check_same(placed, preview)
            return placed

        basis = _basis(household, preview.source, preview.start, preview.slot, lock=True)
        _check_fresh(preview, basis)
        choices = _choices(basis.clashes, choices)

        dropped = set()
        for clash in basis.clashes:
            choice = choices[clash.key]
            if choice == KEEP_EXISTING:
                dropped.update(id(meal) for meal in clash.new)
            elif choice == REPLACE:
                _replace(clash, actor)
        meals = [meal for meal in basis.view.meals if id(meal) not in dropped]
        if not meals:
            raise PlacementError("Nothing to place: every meal kept the one already there.")

        template = basis.template
        if template is None:
            template = _hidden_template(household, basis.version, meals[0])
        plan = MealPlan.objects.create(
            household=household,
            source_template=template,
            name=basis.name,
            start_date=preview.start,
            days=basis.days,
            cook_dates=list(basis.view.cook_days),
            placement_key=preview.placement_key,
        )
        for meal in meals:
            row = Meal.objects.create(
                plan=plan,
                recipe_version=meal.recipe_version,
                date=meal.day,
                slot=meal.slot,
                slot_index=meal.slot_index,
                servings_override=meal.servings_override,
            )
            row.eaters.set(meal.eaters)
        rebuild_prep(plan)  # batches, allocations, frozen flags, prep tasks
        rebuild_shopping(plan)
        return plan


def remove_plan(
    plan: MealPlan, actor: Actor, *, summary: str = REMOVED_SUMMARY, note: dict | None = None
) -> MealPlan:
    """Take a dated plan off the calendar, Today, and Shopping. Returns the removed plan.

    Deletes its batches (with their allocations and prep tasks) and shopping lines; its meals and
    history stay. History gets a `summary` change ("Removed from the calendar") with the actor's
    user, source, and run, and `note` added to its before-snapshot. Plan Undo can't bring a
    removed plan back; the one exception is `restore_plan`, for a plan whose last meal
    `remove_meal` took off. Bumps the revision so open forms reload. Removing a removed plan does
    nothing. Raises `MealPlan.DoesNotExist` for a plan outside the actor's household.
    """
    user = actor.user
    if user is None or not getattr(user, "is_authenticated", False):
        raise MealPlan.DoesNotExist("Plan not found.")
    with transaction.atomic():
        row = (
            MealPlan.objects.select_for_update()
            .filter(pk=getattr(plan, "pk", plan), household__in=actor.households())
            .first()
        )
        if row is None:
            raise MealPlan.DoesNotExist("Plan not found.")
        if row.state != PlanState.REMOVED:
            PlanChange.objects.create(
                plan=row,
                actor=user,
                source=actor.source,
                run=actor.run,  # the model refuses another household's run
                agent=actor.agent or "",
                summary=summary,
                before={**snapshot(row), **(note or {})},
            )
            row.state = PlanState.REMOVED
            row.revision += 1
            row.save(update_fields=["state", "revision", "updated_at"])
            row.batches.all().delete()
            rebuild_shopping(row)
    if isinstance(plan, MealPlan):
        plan.state, plan.revision = row.state, row.revision
    return row


@dataclass(frozen=True)
class MealRemoval:
    """What `remove_meal` did. `whole_plan` when the meal was its plan's last one."""

    plan: MealPlan
    title: str
    whole_plan: bool


def remove_meal(meal: Meal, revision: int | str, actor: Actor) -> MealRemoval:
    """Take one dated meal off the Planner. `revision` is the plan revision the caller read.

    Raises `StaleRevision` if the plan moved on, `EditError` for a removed plan, and
    `Meal.DoesNotExist` or `MealPlan.DoesNotExist` outside the actor's household.
    """
    title = meal.recipe_version.title
    with transaction.atomic():
        target = _lock(meal.plan, actor.user)
        _check_revision(target, revision)
        plan = target.plan
        row = plan.meals.filter(pk=meal.pk).first()
        if row is None:
            raise Meal.DoesNotExist("Meal not found.")
        if plan.meals.exclude(pk=row.pk).exists():
            apply_edit(plan, DeleteMeal(row), plan.revision, actor)
            return MealRemoval(plan, title, whole_plan=False)
        # Note the plan's rotation week, so Undo can refuse once that week is skipped or redone.
        run = getattr(plan, "rotation_run", None)
        remove_plan(
            plan,
            actor,
            summary=PLANNER_REMOVED_SUMMARY,
            note={"rotation_run": run.pk if run else None},
        )
    return MealRemoval(plan, title, whole_plan=True)


def restore_plan(
    plan: MealPlan, revision: int | str, actor: Actor, *, removal: str = PLANNER_REMOVED_SUMMARY
) -> MealPlan:
    """Undo one removal while it is the plan's latest change: the plan goes back on the calendar
    with its meals, cook days, batches, prep, and shopping lines. Shopping checks and edited
    amounts and checked prep tasks come back on the lines and tasks the rebuild recreates, from
    the removal's snapshot. `revision` is the plan revision the caller read.

    `removal` names the removal to undo: `PLANNER_REMOVED_SUMMARY` (the default) for `remove_meal`
    taking a plan's last meal off, or `SKIPPED_SUMMARY` for Don't skip on a rotation week whose
    skip took the plan off (the run must still have this plan). Any other removal (the plan page,
    a placement Undo, Callie) stays removed. For `remove_meal`, so does a rotation week that was
    skipped or placed again since: its run no longer has this plan.
    Raises `StaleRevision` if the plan moved on, `EditError` when it can't be put back,
    `PlanValidationError` if the plan no longer works (an eater left the household), and
    `MealPlan.DoesNotExist` outside the actor's household.
    """
    user = actor.user
    if user is None or not getattr(user, "is_authenticated", False):
        raise MealPlan.DoesNotExist("Plan not found.")
    with transaction.atomic():
        row = (
            MealPlan.objects.select_for_update()
            .filter(pk=getattr(plan, "pk", plan), household__in=actor.households())
            .first()
        )
        if row is None:
            raise MealPlan.DoesNotExist("Plan not found.")
        _check_revision(_Target(row), revision)
        last = row.changes.select_for_update().order_by("-id").first()
        if removal not in (PLANNER_REMOVED_SUMMARY, SKIPPED_SUMMARY):
            raise ValueError(f"Can't undo {removal!r}.")
        if row.state != PlanState.REMOVED or last is None or last.summary != removal:
            raise EditError("This plan can't be put back.")
        run = getattr(row, "rotation_run", None)
        if removal == SKIPPED_SUMMARY:
            if run is None:  # the week was redone since
                raise EditError("This plan can't be put back.")
        else:
            week = last.before.get("rotation_run")
            if week is not None and (run is None or run.pk != week or run.skipped):
                raise EditError("That week was skipped on your rotation, so it can't come back.")
        last.delete()
        row.state = PlanState.UPCOMING
        row.revision += 1
        row.save(update_fields=["state", "revision", "updated_at"])
        rebuild_prep(row)
        rebuild_shopping(row)
        # A removed plan has no lines or tasks of its own, so every snapshot mark goes back.
        _restore_marks(row, last.before, set(), set())
    if isinstance(plan, MealPlan):
        plan.state, plan.revision = row.state, row.revision
    return row
