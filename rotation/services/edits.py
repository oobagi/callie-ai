"""Rotation edits: skip a week, turn the rotation on or off, and add, remove, and reorder rows
(docs/schedules.md#row-menu, #how-weeks-are-assigned, #adding-plans).

- A week is one RotationRun, so a skip is a run with `skipped` set. The placement task (#42)
  leaves any week with a run alone, so a skipped week stays skipped on every rerun. Don't skip
  deletes the skip run and the week lands as usual. Skipping a Callie week whose AI run is still
  going cancels that run, so no model call or draft comes after the skip.
- Edits change only weeks that haven't landed: a decided week (started, placed, or with a Callie
  draft) keeps its run, dated plan, and progress. Week k uses row k mod length until a row edit.
  Each add, remove, or move then re-anchors the rotation from the stored result of the latest
  decided week: the week after it uses the row after the one it used, in the new order, and
  later weeks follow in order. Skips and failed weeks that haven't started keep their date and
  move to the row the new order gives it. So later weeks move up at any point in the cycle, and
  a row added at the end lands last.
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
from dataclasses import dataclass, field

from django.db import transaction

from accounts.models import Household
from ai.models import RunState
from ai.requests import MAX_PROMPT
from ai.runs import cancel_run
from catalog.models import Recipe, RecipeVersion
from planning.models import MAX_DAYS, ChangeSource, MealSlot, PlanState, PlanTemplate
from planning.services.batches import ViewMeal
from planning.services.edits import Actor, EditError
from planning.services.placement import _hidden_template, _recipe_version, remove_plan
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.callie import has_approved_plan, has_live_draft, land_approved
from rotation.services.placement import place_due_weeks
from rotation.services.weeks import (
    WEEK,
    RowWeek,
    entry_for_week,
    first_week_start,
    household_today,
    row_position,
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


PLACE_LATER = "Couldn't place next week's plan yet. Callie tries again within the hour."


@dataclass(frozen=True)
class Placed:
    """What turning the rotation on placed right away. `error` is set when placing stopped before
    making a run (the rotation stays on and the hourly task tries again); a week that couldn't be
    placed is a run with result failed."""

    rotation: Rotation
    runs: list[RotationRun] = field(default_factory=list)
    error: str = ""

    @property
    def failed(self) -> bool:
        return bool(self.error) or any(run.result == RunResult.FAILED for run in self.runs)


def _place_now(rotation: Rotation, today: datetime.date) -> tuple[list[RotationRun], str]:
    """Place what is due now, after the edit commits. Returns the runs made and an error message
    if placing stopped; the edit stands either way and the hourly task catches up."""
    try:
        return place_due_weeks(rotation, today), ""
    except Exception:
        logger.exception("Rotation %s: placing after an edit failed", rotation.pk)
        return [], PLACE_LATER


def _keep_row(rotation: Rotation, run: RotationRun, today: datetime.date) -> None:
    """Don't skip or Try again on a week before the last row edit's anchor: that week's row was
    settled by what it stored, not by the week math (which uses the new order). Move the anchor
    back to that week at that row, so every placement path (now, the hourly task, turning on)
    lands it there. Later weeks come out the same. Call with the rotation row locked.

    If that week's row was removed, the week takes the anchor's row, the one a removal hands
    the week after, and later weeks follow on from it, so no row lands twice in a row."""
    if not (rotation.anchor_week and run.week_start < rotation.anchor_week):
        return
    rows = _rows(rotation)
    position = next((i for i, row in enumerate(rows) if row.pk == run.entry_id), None)
    if position is None:
        if run.entry_id is not None or run.week_start + WEEK != rotation.anchor_week:
            return  # The week math picks, as for any other week.
        position = rotation.anchor_position
    rotation.anchor_week, rotation.anchor_position = run.week_start, position
    rotation.save(update_fields=["anchor_week", "anchor_position", "updated_at"])
    for later in rotation.runs.filter(
        week_start__gt=max(today, run.week_start), meal_plan=None, generation_run=None
    ):
        entry = entry_for_week(rotation, later.week_start, rows)
        if entry is not None and later.entry_id != entry.pk:
            later.entry = entry
            later.save(update_fields=["entry", "updated_at"])


def _check_monday(start) -> datetime.date:
    if not isinstance(start, datetime.date) or isinstance(start, datetime.datetime):
        raise EditError("Pick a week.")
    if start.isoweekday() != 1:
        raise EditError("Rotation weeks start on Monday.")
    return start


def _rows(rotation: Rotation) -> list[RotationEntry]:
    return list(rotation.entries.order_by("position", "id"))


def _renumber(rows: list[RotationEntry]) -> None:
    moved = []
    for position, row in enumerate(rows):
        if row.position != position:
            row.position = position
            moved.append(row)
    # Positions are unique but deferred, so a swap is fine inside the transaction.
    RotationEntry.objects.bulk_update(moved, ["position"])


def _is_decided(run: RotationRun, today: datetime.date) -> bool:
    """A week whose row is settled: it started, landed a plan, or has a Callie draft. Other runs
    (a skip or a failed week that hasn't started) keep only their date: each edit points them at
    the row the new order gives that week, so they show on that row and stay reversible."""
    return bool(run.meal_plan_id or run.generation_run_id or run.week_start <= today)


@dataclass(frozen=True)
class _Before:
    """The rotation just before a row edit: the row order, the latest decided week and the row
    it used, and the row the week after it would have used."""

    rows: list[RotationEntry]
    week: datetime.date | None
    entry_id: int | None
    next_position: int | None


def _before(rotation: Rotation, today: datetime.date) -> _Before:
    rows = _rows(rotation)
    if rotation.started_on is None:
        return _Before(rows, None, None, None)
    runs = rotation.runs.filter(week_start__gte=rotation.started_on).order_by("-week_start")
    last = next((run for run in runs if _is_decided(run, today)), None)
    if last is None:
        return _Before(rows, None, None, None)
    following = last.week_start + WEEK
    return _Before(
        rows, last.week_start, last.entry_id, row_position(rotation, following, len(rows))
    )


def _reanchor(rotation: Rotation, before: _Before, today: datetime.date) -> None:
    """After rows were added, removed, or moved: the week after the latest decided one uses the
    row after the one that week used, in the new order, and later weeks follow in order. Row 1
    goes first if nothing is decided yet or the list was empty. Skips and failed weeks that
    haven't started then point at their week's row in the new order."""
    after = _rows(rotation)
    anchor_week, anchor_position = None, 0
    if rotation.started_on is not None and after and before.week is not None:
        anchor_week = before.week + WEEK
        kept = {row.pk: index for index, row in enumerate(after)}
        if before.entry_id in kept:
            anchor_position = (kept[before.entry_id] + 1) % len(after)
        elif before.rows and before.next_position is not None:
            # The row that week used is gone: the next row still there in the old order goes.
            i = before.next_position
            later = before.rows[i:] + before.rows[:i]
            anchor_position = next((kept[row.pk] for row in later if row.pk in kept), 0)
    if (rotation.anchor_week, rotation.anchor_position) != (anchor_week, anchor_position):
        rotation.anchor_week, rotation.anchor_position = anchor_week, anchor_position
        rotation.save(update_fields=["anchor_week", "anchor_position", "updated_at"])
    if not after or rotation.started_on is None:
        return
    for run in rotation.runs.filter(week_start__gt=today, meal_plan=None, generation_run=None):
        entry = entry_for_week(rotation, run.week_start, after)
        if entry is not None and run.entry_id != entry.pk:
            run.entry = entry
            run.save(update_fields=["entry", "updated_at"])


def remove_rows(rotation: Rotation, rows, today: datetime.date | None = None) -> int:
    """Delete `rows` (a queryset of the rotation's rows) and return how many went. Later weeks
    move up; the rotation turns off if no rows are left. Call with the rotation row locked.
    Weeks already placed keep their dated plans; their runs lose the row link."""
    today = _today(rotation.household, today)
    before = _before(rotation, today)
    removed, _ = rows.filter(rotation=rotation).delete()
    _renumber(_rows(rotation))
    _reanchor(rotation, before, today)
    if not rotation.entries.exists() and rotation.is_on:
        rotation.is_on = False
        rotation.save(update_fields=["is_on", "updated_at"])
    return removed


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
        if rotation.started_on is None:
            raise EditError("Turn on your rotation to skip a week.")
        if week_end(start) < today:
            raise EditError("That week is over.")
        if start < rotation.started_on:
            raise EditError("The rotation hadn't started that week.")
        run = (
            rotation.runs.select_related("meal_plan", "generation_run")
            .filter(week_start=start)
            .first()
        )
        if run is not None and run.skipped:
            return run
        if run is None:
            run = RotationRun(rotation=rotation, week_start=start)
            run.entry = entry_for_week(rotation, start)
        plan = run.meal_plan
        if plan is not None and plan.state != PlanState.REMOVED:
            if not confirm:
                raise OnPlanner(run)
            remove_plan(plan, actor or Actor(household.owner, ChangeSource.MANUAL, system=True))
        ai_run = run.generation_run
        if ai_run is not None and ai_run.state in (
            RunState.QUEUED,
            RunState.RUNNING,
            RunState.WAITING,
        ):
            cancel_run(ai_run)  # a running one stops before its next model call
        run.skipped, run.result, run.reason, run.meal_plan = True, RunResult.SKIPPED, "", None
        run.save()
        return run


def unskip_week(
    rotation: Rotation, week_start: datetime.date, *, today: datetime.date | None = None
) -> list[RotationRun]:
    """Don't skip: the week lands as usual. Deletes the skip run so the placement task places the
    week; if it is due now it lands right away. Returns the runs made now.

    A Callie week whose draft is still live keeps its run and goes back to draft waiting, so no
    second AI run starts; returns no runs then. One approved before the skip places its saved
    plan again and returns its run. Any other Callie week (its run failed, was cancelled, or was
    discarded) drafts afresh.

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
        ai_run = run.generation_run
        if has_approved_plan(ai_run):
            land_approved(household, run)
            return [run]
        if has_live_draft(ai_run):
            # A Callie week keeps its draft: back to waiting, not a second AI run.
            run.skipped, run.result, run.reason = False, RunResult.DRAFT_WAITING, ""
            run.save(update_fields=["skipped", "result", "reason", "updated_at"])
            return []
        _keep_row(rotation, run, today)
        run.delete()
    return _place_now(rotation, today)[0]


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
        _keep_row(rotation, run, today)
        run.delete()
    return _place_now(rotation, today)[0]


# On and off


def turn_on(rotation: Rotation, *, today: datetime.date | None = None) -> Placed:
    """Turn the rotation on and place the due week right away. Returns the rotation and what was
    placed; `failed` tells the caller if that didn't work (the rotation stays on).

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
    runs, error = _place_now(rotation, today)
    return Placed(rotation, runs, error)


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
    if len(prompt) > MAX_PROMPT:
        raise EditError(f"Keep it under {MAX_PROMPT} characters.")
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
        before = _before(rotation, today)
        entry = RotationEntry.objects.create(rotation=rotation, position=len(before.rows), **fields)
        _reanchor(rotation, before, today)
        return next(row for row in row_weeks(rotation, today) if row.entry == entry)


def _entry(rotation: Rotation, entry: RotationEntry) -> RotationEntry:
    row = rotation.entries.filter(pk=entry.pk).first()
    if row is None:
        raise RotationEntry.DoesNotExist("Row not found.")
    return row


def remove_entry(entry: RotationEntry, *, today: datetime.date | None = None) -> None:
    """Remove a row: later weeks move up. Removing the last row turns the rotation off. Weeks
    that already landed keep their dated plans; their runs lose the row link."""
    with transaction.atomic():
        household, rotation = _lock(entry.rotation)
        row = _entry(rotation, entry)
        remove_rows(rotation, rotation.entries.filter(pk=row.pk), _today(household, today))


def move_entry(
    entry: RotationEntry, position: int, *, today: datetime.date | None = None
) -> list[RotationEntry]:
    """Move a row to `position` (0 is first) and return the rows in their new order. Only weeks
    that haven't landed change: the next one uses the row after the one the week before it used,
    in the new order."""
    with transaction.atomic():
        household, rotation = _lock(entry.rotation)
        today = _today(household, today)
        before = _before(rotation, today)
        rows = list(before.rows)
        row = _entry(rotation, entry)
        if isinstance(position, bool) or not isinstance(position, int):
            raise EditError("Pick a spot in the list.")
        if not 0 <= position < len(rows):
            raise EditError("Pick a spot in the list.")
        rows = [r for r in rows if r.pk != row.pk]
        rows.insert(position, row)
        _renumber(rows)
        _reanchor(rotation, before, today)
        return rows
