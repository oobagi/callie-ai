"""Rotation edits: skip a week, turn the rotation on or off, and add, remove, and reorder rows
(docs/schedules.md#row-menu, #how-weeks-are-assigned, #adding-plans).

- A week is one RotationRun, so a skip is a run with `skipped` set. The placement task (#42)
  leaves any week with a run alone, so a skipped week stays skipped on every rerun. Don't skip
  deletes the skip run and the week lands as usual.
- Edits change only weeks that haven't landed: a week with a run keeps it, and its dated plan and
  progress stay. Row k mod length applies to the weeks without one (`weeks.row_weeks`).
- Turning the rotation on, Don't skip, and Try again place the due week right away
  (`place_due_weeks`), so a rotation turned on late Sunday lands Monday's week instead of
  missing it.

Callers pass rows they already scoped to the user's household (views do, like every other
lookup). Each edit locks the household row first, the same order the placement task uses, so an
edit and a placement never interleave.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Mapping

from django.db import transaction

from accounts.models import Household
from catalog.models import Recipe, RecipeVersion
from planning.models import MAX_DAYS, ChangeSource, MealSlot, PlanState, PlanTemplate
from planning.services.batches import ViewMeal
from planning.services.edits import Actor, EditError
from planning.services.placement import _hidden_template, _recipe_version, remove_plan
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.placement import place_due_weeks
from rotation.services.weeks import (
    RowWeek,
    entry_for_week,
    first_week_start,
    household_today,
    row_weeks,
    week_end,
)

logger = logging.getLogger(__name__)


class OnPlanner(EditError):
    """Skipping a week that already landed takes its dated plan off the planner. The caller asks
    first, then skips again with `confirm=True`."""

    def __init__(self, run: RotationRun):
        self.run = run
        self.plan = run.meal_plan
        super().__init__(f"{self.plan.name} comes off your planner for that week.")


def _lock(rotation: Rotation) -> tuple[Household, Rotation]:
    """The household row, then the rotation row, both locked. Raises `Rotation.DoesNotExist` if
    the rotation is gone."""
    household = (
        Household.objects.select_for_update().select_related("owner").get(pk=rotation.household_id)
    )
    return household, Rotation.objects.select_for_update().get(pk=rotation.pk)


def _today(household: Household, today: datetime.date | None) -> datetime.date:
    return today or household_today(household)


def _place_now(rotation: Rotation, today: datetime.date) -> list[RotationRun]:
    """Place what is due now. Runs after the edit commits; if it fails the hourly task catches
    up, so the edit stands."""
    try:
        return place_due_weeks(rotation, today)
    except Exception:
        logger.exception("Rotation %s: placing after an edit failed", rotation.pk)
        return []


def _check_monday(start) -> datetime.date:
    if not isinstance(start, datetime.date) or isinstance(start, datetime.datetime):
        raise EditError("Pick a week.")
    if start.isoweekday() != 1:
        raise EditError("Rotation weeks start on Monday.")
    return start


def close_gaps(rotation: Rotation) -> None:
    """Number the rows 0, 1, 2... in their order, and turn the rotation off if none are left.
    Call with the rotation row locked, after removing rows."""
    rows = list(rotation.entries.order_by("position", "id"))
    _renumber(rows)
    if not rows and rotation.is_on:
        rotation.is_on = False
        rotation.save(update_fields=["is_on", "updated_at"])


def _renumber(rows: list[RotationEntry]) -> None:
    moved = []
    for position, row in enumerate(rows):
        if row.position != position:
            row.position = position
            moved.append(row)
    # Positions are unique but deferred, so a swap is fine inside the transaction.
    RotationEntry.objects.bulk_update(moved, ["position"])


# Skip and Don't skip


def skip_week(
    rotation: Rotation,
    week_start: datetime.date,
    *,
    confirm: bool = False,
    actor: Actor | None = None,
    today: datetime.date | None = None,
) -> RotationRun:
    """Skip the week starting `week_start`: nothing lands that week. Returns its run.

    A week already on the planner raises `OnPlanner` unless `confirm` is set; then its dated plan
    comes off the planner (`remove_plan`, as `actor`, default the owner by hand). A week that
    failed or is waiting on a draft is skipped too. Skipping a skipped week does nothing. A week
    that ended, or one before the rotation's first week, can't be skipped.
    """
    start = _check_monday(week_start)
    with transaction.atomic():
        household, rotation = _lock(rotation)
        today = _today(household, today)
        if week_end(start) < today:
            raise EditError("That week is over.")
        if rotation.started_on and start < rotation.started_on:
            raise EditError("The rotation hadn't started that week.")
        run = rotation.runs.select_related("meal_plan").filter(week_start=start).first()
        if run is not None and run.skipped:
            return run
        if run is None:
            run = RotationRun(rotation=rotation, week_start=start)
            run.entry = entry_for_week(rotation, start)
        plan = run.meal_plan
        if plan is not None and plan.state != PlanState.REMOVED:
            if not confirm:
                raise OnPlanner(run)
            remove_plan(plan, actor or Actor(household.owner, ChangeSource.MANUAL))
        run.skipped, run.result, run.reason, run.meal_plan = True, RunResult.SKIPPED, "", None
        run.save()
        return run


def unskip_week(
    rotation: Rotation, week_start: datetime.date, *, today: datetime.date | None = None
) -> list[RotationRun]:
    """Don't skip: the week lands as usual. Deletes the skip run so the placement task places the
    week; if it is due now it lands right away. Returns the runs made now.

    A week that started stays skipped (it would land with days already gone). Doing nothing when
    the week isn't skipped keeps a double tap harmless.
    """
    start = _check_monday(week_start)
    with transaction.atomic():
        household, rotation = _lock(rotation)
        today = _today(household, today)
        run = rotation.runs.filter(week_start=start, skipped=True).first()
        if run is None:
            return []
        if start <= today:
            raise EditError("This week has started, so it stays skipped.")
        run.delete()
    return _place_now(rotation, today)


def retry_week(
    rotation: Rotation, week_start: datetime.date, *, today: datetime.date | None = None
) -> list[RotationRun]:
    """Try again on a failed week: deletes the failed run and places the week again if it is due.
    Returns the runs made now. A failed run is final until then.

    Only a failed week that hasn't started can be tried again. Doing nothing when the week has no
    failed run keeps a double tap harmless.
    """
    start = _check_monday(week_start)
    with transaction.atomic():
        household, rotation = _lock(rotation)
        today = _today(household, today)
        run = rotation.runs.filter(week_start=start).first()
        if run is None:
            return []
        if run.result != RunResult.FAILED:
            raise EditError("Only a week that failed can be tried again.")
        if start <= today:
            raise EditError("This week has started.")
        run.delete()
    return _place_now(rotation, today)


# On and off


def turn_on(rotation: Rotation, *, today: datetime.date | None = None) -> Rotation:
    """Turn the rotation on and place the due week right away.

    The first time, it starts with next Monday's week. Turned on again, it keeps `started_on`:
    weeks fill from today on and weeks while it was off count as skipped (the placement task marks
    them). Raises `EditError` while the list is empty: the switch is disabled then.
    """
    with transaction.atomic():
        household, rotation = _lock(rotation)
        today = _today(household, today)
        if not rotation.entries.exists():
            raise EditError("Add a plan to your rotation first.")
        if not rotation.is_on:
            rotation.started_on = rotation.started_on or first_week_start(today)
            rotation.is_on = True
            rotation.save(update_fields=["started_on", "is_on", "updated_at"])
    _place_now(rotation, today)
    return rotation


def turn_off(rotation: Rotation) -> Rotation:
    """Turn the rotation off: nothing new lands. Weeks already on the planner stay."""
    with transaction.atomic():
        _household, rotation = _lock(rotation)
        if rotation.is_on:
            rotation.is_on = False
            rotation.save(update_fields=["is_on", "updated_at"])
    return rotation


# Rows


def _callie_row(request) -> dict:
    """The prompt, days, and meals of a Callie row, checked. `request` is a mapping."""
    if not isinstance(request, Mapping):
        raise TypeError("A Callie request is a mapping of prompt, days, and meals.")
    prompt = request.get("prompt")
    prompt = prompt.strip() if isinstance(prompt, str) else ""
    if not prompt:
        raise EditError("Tell Callie what to plan.")
    days = request.get("days")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_DAYS:
        raise EditError(f"Pick 1 to {MAX_DAYS} days.")
    meals = request.get("meals")
    if isinstance(meals, str) or not meals or any(m not in MealSlot.values for m in meals):
        raise EditError("Pick at least one meal.")
    return {"prompt": prompt, "days": days, "meals": [m for m in MealSlot.values if m in meals]}


def _saved_plan(household: Household, template: PlanTemplate) -> PlanTemplate:
    """The saved plan, locked so an archive can't slip in between the check and the new row."""
    row = PlanTemplate.objects.select_for_update().filter(pk=template.pk, household=household)
    row = row.first()
    if row is None:
        raise PlanTemplate.DoesNotExist("Plan not found.")
    if row.is_draft:
        raise EditError("Save the plan before adding it to your rotation.")
    if row.is_archived:
        raise EditError("Archived plans can't join the rotation.")
    return row


def add_to_rotation(
    household: Household,
    template: PlanTemplate | None = None,
    recipe: Recipe | RecipeVersion | None = None,
    callie_request: Mapping | None = None,
    *,
    slot: str = MealSlot.DINNER,
    today: datetime.date | None = None,
) -> RowWeek:
    """Add one row at the end of the household's rotation and return it with the week it lands.

    Pass exactly one of a saved plan, a recipe, or a Callie request (`prompt`, `days`, `meals`).
    A recipe becomes a hidden 1-day plan with one meal in `slot` for the whole household. Drafts
    and archived plans can't join. Makes the rotation if the household has none; adding doesn't
    turn it on.
    """
    if sum(source is not None for source in (template, recipe, callie_request)) != 1:
        raise TypeError("Add one saved plan, recipe, or Callie request.")
    fields = _callie_row(callie_request) if callie_request is not None else {}
    if recipe is not None and slot not in MealSlot.values:
        raise EditError("Pick a meal slot.")
    with transaction.atomic():
        household = Household.objects.select_for_update().get(pk=household.pk)
        today = _today(household, today)
        if template is not None:
            fields["template"] = _saved_plan(household, template)
        elif recipe is not None:
            version = _recipe_version(household, recipe)
            meal = ViewMeal(
                recipe_version=version, day=0, slot=slot, eaters=tuple(household.members.all())
            )
            fields["template"] = _hidden_template(household, version, meal)
        rotation, _ = Rotation.objects.get_or_create(household=household)
        rotation = Rotation.objects.select_for_update().get(pk=rotation.pk)
        entry = RotationEntry.objects.create(
            rotation=rotation, position=rotation.entries.count(), **fields
        )
        return next(row for row in row_weeks(rotation, today) if row.entry == entry)


def _entry(rotation: Rotation, entry: RotationEntry) -> RotationEntry:
    row = rotation.entries.filter(pk=entry.pk).first()
    if row is None:
        raise RotationEntry.DoesNotExist("Row not found.")
    return row


def remove_entry(entry: RotationEntry) -> None:
    """Remove a row: later weeks move up. Removing the last row turns the rotation off. Weeks
    that already landed keep their dated plans; their runs lose the row link."""
    with transaction.atomic():
        _household, rotation = _lock(entry.rotation)
        _entry(rotation, entry).delete()
        close_gaps(rotation)


def move_entry(entry: RotationEntry, position: int) -> list[RotationEntry]:
    """Move a row to `position` (0 is first) and return the rows in their new order. Only weeks
    that haven't landed change."""
    with transaction.atomic():
        _household, rotation = _lock(entry.rotation)
        rows = list(rotation.entries.order_by("position", "id"))
        row = _entry(rotation, entry)
        if isinstance(position, bool) or not isinstance(position, int):
            raise EditError("Pick a spot in the list.")
        if not 0 <= position < len(rows):
            raise EditError("Pick a spot in the list.")
        rows = [r for r in rows if r.pk != row.pk]
        rows.insert(position, row)
        _renumber(rows)
        return rows
