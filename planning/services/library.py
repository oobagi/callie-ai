"""The library of saved plans (docs/library.md#saved-plans-view).

- `save_to_library` copies a dated plan's meals into a new saved plan, with relative days counted
  from the dated plan's start. Later edits on either side don't affect the other
  (docs/data.md#saved-patterns-vs-dated-instances).
- `duplicate_template` copies a saved plan; `rename_template` renames it; `set_template_favorite`,
  `archive_template`, and `unarchive_template` flip its flags. Names and flags aren't plan
  content, so they keep the revision and add no History entry.
- `saved_plans` lists a household's plans for the Saved plans page: what each card shows, its next
  use on the calendar or in the rotation, and the restriction warning badge. Hidden 1-day plans
  never show.

Every action takes an `Actor` and finds the plan through the actor's household, so another
household's plan raises `PlanTemplate.DoesNotExist` (a 404 in views) and nothing changes.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Prefetch

from accounts.models import Household
from planning.models import MealPlan, MealSlot, PlanState, PlanTemplate, TemplateMeal
from planning.services.batches import PlanValidationError, PlanView, compute_batches
from planning.services.edits import Actor, EditError, _lock
from planning.services.warnings import break_diets
from rotation.models import Rotation, RotationEntry
from rotation.services.weeks import household_today, row_weeks

_NAME = PlanTemplate._meta.get_field("name").max_length


def save_to_library(plan: MealPlan, name: str, actor: Actor) -> PlanTemplate:
    """Copy a dated plan's meals and cook days into a new saved plan named `name`.

    Raises `MealPlan.DoesNotExist` for a plan outside the actor's household, `EditError` for a
    blank or long name or a removed plan, and `PlanValidationError` if the copy would have errors.
    Any of these saves nothing. The dated plan is unchanged.
    """
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        raise EditError("Name the plan.")
    if len(name) > _NAME:
        raise EditError(f"Use a name of {_NAME} characters or fewer.")
    if not isinstance(plan, MealPlan):
        raise TypeError("Save to library copies a dated plan.")

    with transaction.atomic():
        dated = _lock(plan, actor.user).plan
        start = dated.start_date
        template = PlanTemplate.objects.create(
            household_id=dated.household_id,
            name=name,
            days=dated.days,
            cook_days=sorted((day - start).days for day in dated.cook_dates),
        )
        for meal in dated.meals.prefetch_related("eaters"):
            row = TemplateMeal.objects.create(
                template=template,
                recipe_version_id=meal.recipe_version_id,
                day=(meal.date - start).days,
                slot=meal.slot,
                slot_index=meal.slot_index,
                servings_override=meal.servings_override,
            )
            row.eaters.set(meal.eaters.all())
        _batches, errors = compute_batches(PlanView.from_template(template))
        if errors:
            raise PlanValidationError(errors)
        return template


# Saved plans views (the filter chips).
ALL = "all"
FAVORITES = "favorites"
IN_PLANNER = "in_planner"
DRAFTS = "drafts"
ARCHIVED = "archived"
VIEWS = (ALL, FAVORITES, IN_PLANNER, DRAFTS, ARCHIVED)

# Where a next use comes from.
CALENDAR = "calendar"
ROTATION = "rotation"

_COPY_SUFFIX = " copy"


class InRotation(EditError):
    """Archiving a plan the rotation lists needs the caller to confirm removing its rows."""

    def __init__(self, rows: int):
        self.rows = rows
        super().__init__("This plan is in your rotation.")


def _saved(template: PlanTemplate, actor: Actor) -> PlanTemplate:
    """The locked saved plan if it is in the actor's household. Hidden 1-day plans read as missing:
    they never show in the library."""
    if not isinstance(template, PlanTemplate):
        raise TypeError("Library actions take a saved plan.")
    row = _lock(template, actor.user).plan
    if row.is_hidden:
        raise PlanTemplate.DoesNotExist("Plan not found.")
    return row


def _copy_name(name: str) -> str:
    base = (name or "Plan").strip()[: _NAME - len(_COPY_SUFFIX)].rstrip()
    return f"{base}{_COPY_SUFFIX}"


def duplicate_template(template: PlanTemplate, actor: Actor) -> PlanTemplate:
    """Copy a saved plan's meals, eaters, servings, and cook days into a new saved plan named
    "<name> copy". The copy starts unfavorited and unarchived. A draft can't be duplicated."""
    with transaction.atomic():
        source = _saved(template, actor)
        if source.is_draft:
            raise EditError("Save the plan before duplicating it.")
        copy = PlanTemplate.objects.create(
            household_id=source.household_id,
            name=_copy_name(source.name),
            days=source.days,
            cook_days=list(source.cook_days),
        )
        for meal in source.meals.prefetch_related("eaters"):
            row = TemplateMeal.objects.create(
                template=copy,
                recipe_version_id=meal.recipe_version_id,
                day=meal.day,
                slot=meal.slot,
                slot_index=meal.slot_index,
                servings_override=meal.servings_override,
            )
            row.eaters.set(meal.eaters.all())
        return copy


def _clean_name(name) -> str:
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        raise EditError("Name the plan.")
    if len(name) > _NAME:
        raise EditError(f"Use a name of {_NAME} characters or fewer.")
    return name


def rename_template(template: PlanTemplate, name: str, actor: Actor) -> PlanTemplate:
    """Rename a saved plan or draft. Raises `EditError` for a blank or long name."""
    name = _clean_name(name)
    with transaction.atomic():
        row = _saved(template, actor)
        if row.name != name:
            row.name = name
            row.save(update_fields=["name", "updated_at"])
        return row


def set_template_favorite(template: PlanTemplate, favorite: bool, actor: Actor) -> PlanTemplate:
    """Favorite or unfavorite a saved plan or draft. Setting the current value is a no-op."""
    with transaction.atomic():
        row = _saved(template, actor)
        if row.is_favorite != bool(favorite):
            row.is_favorite = bool(favorite)
            row.save(update_fields=["is_favorite", "updated_at"])
        return row


def _rotation_rows(template: PlanTemplate):
    return RotationEntry.objects.filter(template=template)


def _remove_rotation_rows(template: PlanTemplate) -> int:
    """Delete the rotation's rows for `template`, close the gaps in the order, and turn the
    rotation off if no rows are left (docs/schedules.md#how-weeks-are-assigned). Weeks already
    placed keep their dated plans; their runs keep the week but lose the row link."""
    rotation = Rotation.objects.select_for_update().filter(household_id=template.household_id)
    rotation = rotation.first()
    if rotation is None:
        return 0
    removed, _ = RotationEntry.objects.filter(rotation=rotation, template=template).delete()
    rows = list(rotation.entries.order_by("position", "id"))
    for position, row in enumerate(rows):
        if row.position != position:
            row.position = position
            row.save(update_fields=["position"])
    if not rows and rotation.is_on:
        rotation.is_on = False
        rotation.save(update_fields=["is_on", "updated_at"])
    return removed


def archive_template(
    template: PlanTemplate, actor: Actor, *, remove_from_rotation: bool = False
) -> PlanTemplate:
    """Archive a saved plan: it leaves the lists and can't join the rotation.

    If the rotation lists it, this raises `InRotation` unless `remove_from_rotation` is set; then
    its rows come off the rotation in the same transaction (docs/data.md#lifecycle-and-deletion).
    Dated plans already placed stay. Drafts are discarded, not archived.
    """
    with transaction.atomic():
        row = _saved(template, actor)
        if row.is_draft:
            raise EditError("Discard a draft instead of archiving it.")
        if row.is_archived:
            return row
        rows = _rotation_rows(row).count()
        if rows and not remove_from_rotation:
            raise InRotation(rows)
        if rows:
            _remove_rotation_rows(row)
        row.is_archived = True
        row.save(update_fields=["is_archived", "updated_at"])
        return row


def unarchive_template(template: PlanTemplate, actor: Actor) -> PlanTemplate:
    """Bring an archived plan back to the lists (the archive toast's Undo). Rotation rows removed
    by the archive don't come back."""
    with transaction.atomic():
        row = _saved(template, actor)
        if row.is_archived:
            row.is_archived = False
            row.save(update_fields=["is_archived", "updated_at"])
        return row


@dataclass(frozen=True)
class Filters:
    """What the Saved plans page asks for. `query` matches a plan's name or a meal's cuisine,
    ignoring case. `view` is one of `VIEWS`."""

    query: str = ""
    view: str = ALL

    @classmethod
    def from_mapping(cls, data: Mapping | None) -> Filters:
        """Read `q` and `view` from a GET query dict. An unknown view reads as All."""
        data = data or {}
        query = data.get("q") or ""
        view = data.get("view") or ALL
        return cls(query=str(query).strip()[:_NAME], view=view if view in VIEWS else ALL)


@dataclass(frozen=True)
class NextUse:
    """The next time a plan is on the planner (`CALENDAR`) or due from the rotation (`ROTATION`).
    `plan` is the dated plan for a calendar use."""

    start: datetime.date
    end: datetime.date
    where: str
    plan: MealPlan | None = None


@dataclass(frozen=True)
class SavedPlan:
    """One card on the Saved plans page.

    `servings` adds every meal's servings. `slots` are the meal slots the plan uses, in day order.
    `recipe_versions` are its distinct recipes in meal order, for the card's photos.
    """

    template: PlanTemplate
    meal_count: int
    servings: Decimal
    people: int
    slots: tuple[str, ...]
    cuisines: frozenset[str]
    recipe_versions: tuple
    next_use: NextUse | None
    in_planner: bool
    in_rotation: bool
    breaks_restrictions: bool

    @property
    def is_draft(self) -> bool:
        return self.template.is_draft

    @property
    def meal_label(self) -> str:
        """ "10 meals", or "5 lunches" when every meal is in one slot."""
        count = self.meal_count
        if len(self.slots) == 1 and count:
            word = MealSlot(self.slots[0]).label.lower()
            plural = f"{word}es" if word.endswith("h") else f"{word}s"
            return f"{count} {word if count == 1 else plural}"
        return f"{count} meal" if count == 1 else f"{count} meals"


def _calendar_uses(household: Household, ids: set[int], today: datetime.date) -> dict:
    """Each template's earliest dated plan that hasn't ended, from its placements."""
    found: dict[int, NextUse] = {}
    plans = MealPlan.objects.filter(
        household=household,
        source_template_id__in=ids,
        state=PlanState.UPCOMING,
        start_date__gte=today - datetime.timedelta(days=6),
    ).order_by("start_date", "id")
    for plan in plans:
        if plan.end_date < today or plan.source_template_id in found:
            continue
        found[plan.source_template_id] = NextUse(plan.start_date, plan.end_date, CALENDAR, plan)
    return found


def _rotation_uses(household: Household, templates: dict, today: datetime.date) -> dict:
    """Each template's next rotation week, if the rotation is on. When the row's week this cycle
    already has a run (placed, skipped, or failed), its next use is the same week next cycle: a
    placed week shows as a calendar use until it ends."""
    rotation = Rotation.objects.filter(household=household, is_on=True).first()
    if rotation is None:
        return {}
    rows = row_weeks(rotation, today)
    cycle = datetime.timedelta(weeks=len(rows))
    found: dict[int, NextUse] = {}
    for row in rows:
        template = templates.get(row.entry.template_id)
        if template is None:
            continue
        start = row.week_start + cycle if row.run is not None else row.week_start
        end = start + datetime.timedelta(days=template.days - 1)
        if template.pk not in found or start < found[template.pk].start:
            found[template.pk] = NextUse(start, end, ROTATION)
    return found


def _matches(template: PlanTemplate, cuisines: frozenset[str], query: str) -> bool:
    needle = query.casefold()
    return needle in template.name.casefold() or any(needle in c.casefold() for c in cuisines)


def saved_plans(
    household: Household, filters: Filters | None = None, today: datetime.date | None = None
) -> list[SavedPlan]:
    """The household's saved plans and drafts for the Saved plans page, favorites first, then by
    name. Hidden 1-day plans never show. All leaves out archived plans; Archived shows only them.

    `today` is the household's date (default: now in its timezone). Next use is the earliest of
    its dated plans that hasn't ended and its next rotation week.
    """
    filters = filters or Filters()
    today = today or household_today(household)
    rows = PlanTemplate.objects.filter(household=household, is_hidden=False)
    rows = rows.filter(is_archived=filters.view == ARCHIVED)
    if filters.view == FAVORITES:
        rows = rows.filter(is_favorite=True)
    elif filters.view == DRAFTS:
        rows = rows.filter(is_draft=True)
    meals = TemplateMeal.objects.select_related("recipe_version__recipe").prefetch_related("eaters")
    templates = {
        row.pk: row
        for row in rows.order_by("-is_favorite", "name", "id").prefetch_related(
            Prefetch("meals", queryset=meals)
        )
    }
    calendar = _calendar_uses(household, set(templates), today)
    rotation = _rotation_uses(household, templates, today)
    listed = set(
        RotationEntry.objects.filter(
            rotation__household=household, template_id__in=templates
        ).values_list("template_id", flat=True)
    )

    views = {pk: PlanView.from_template(template) for pk, template in templates.items()}
    breaks = dict(zip(views, break_diets(list(views.values())), strict=True))

    cards = []
    for template in templates.values():
        view = views[template.pk]
        cuisines = frozenset(tag for meal in view.meals for tag in meal.recipe_version.cuisine_tags)
        if filters.query and not _matches(template, cuisines, filters.query):
            continue
        uses = [use for use in (calendar.get(template.pk), rotation.get(template.pk)) if use]
        in_planner = template.pk in calendar
        if filters.view == IN_PLANNER and not in_planner:
            continue
        versions = list(dict.fromkeys(meal.recipe_version for meal in view.meals))
        cards.append(
            SavedPlan(
                template=template,
                meal_count=len(view.meals),
                servings=sum((meal.servings for meal in view.meals), Decimal(0)),
                people=len({eater.pk for meal in view.meals for eater in meal.eaters}),
                slots=tuple(dict.fromkeys(meal.slot for meal in view.meals)),
                cuisines=cuisines,
                recipe_versions=tuple(versions),
                next_use=min(uses, key=lambda use: use.start, default=None),
                in_planner=in_planner,
                in_rotation=template.pk in listed,
                breaks_restrictions=breaks[template.pk],
            )
        )
    return cards
