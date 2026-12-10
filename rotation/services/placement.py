"""Rotation placement: the daily task's work (docs/schedules.md#execution-rules).

Each household's date comes from its own timezone. On any day, next Monday's week is due: it lands
7 days before it starts, or later the same week if the task missed a day. A week that already
started with no run gets a skipped run (the task was down), so rows stay tied to dates.

- A saved-plan row lands as it is, starting that Monday, through calendar placement (#20). A plan
  shorter than 7 days leaves the rest of the week open. Clashes keep both. No AI calls.
- A week that already has a RotationRun (placed, skipped, failed, or any other result) is left
  alone. The household row is locked while a rotation's weeks are placed, and the run is unique by
  (rotation, week start), so a repeated or concurrent run places each week once.
- A placement that fails records result failed with a reason and leaves the calendar unchanged.
- A Callie row's week starts an AI run that drafts the plan, and reads "draft waiting" until the
  user approves it (`rotation.services.callie`, #43). Waiting weeks are brought up to date with
  their AI runs first.
"""

from __future__ import annotations

import datetime
import logging

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import Household
from accounts.scoping import StaleRevision
from planning.models import ChangeSource
from planning.services.batches import PlanValidationError
from planning.services.edits import Actor, EditError
from planning.services.placement import KEEP_BOTH, apply_placement, preview_placement
from rotation.models import Rotation, RotationRun, RunResult
from rotation.services.callie import draft_week, sync_callie_weeks
from rotation.services.weeks import WEEK, entry_for_week, household_today, week_start

logger = logging.getLogger(__name__)

_REASON = RotationRun._meta.get_field("reason").max_length
INVALID_PLAN = "This plan has problems to fix before it can be placed."
UNEXPECTED = "Something went wrong placing this week."


def _weeks(started_on: datetime.date, today: datetime.date) -> list[datetime.date]:
    """Every week from the rotation's first through next Monday's: the ones that started (to mark
    missed) and the one that is due now."""
    due = week_start(today) + WEEK
    count = max((due - started_on).days // 7 + 1, 0)
    return [started_on + WEEK * k for k in range(count)]


def _pending(rotation: Rotation, today: datetime.date):
    """(week start, row) for each week that needs a run now. Empty when the rotation is off."""
    if not rotation.is_on or rotation.started_on is None:
        return []
    entries = list(rotation.entries.order_by("position", "id"))
    if not entries:
        return []
    weeks = _weeks(rotation.started_on, today)
    taken = set(
        rotation.runs.filter(week_start__gte=rotation.started_on).values_list(
            "week_start", flat=True
        )
    )
    pending = []
    for start in weeks:
        entry = entry_for_week(rotation, start, entries)
        if start in taken or entry is None:
            continue
        pending.append((start, entry))
    return pending


def _reason(error: Exception) -> str:
    if isinstance(error, PlanValidationError):
        reason = INVALID_PLAN
    elif isinstance(error, ValidationError):
        reason = " ".join(error.messages)
    else:
        reason = str(error) or UNEXPECTED
    return reason[:_REASON]


def _place(household: Household, entry, start: datetime.date, actor: Actor):
    """Place the row's saved plan from `start`, keeping both meals on every clash. Raises what
    placement raises; the caller's savepoint undoes anything half done."""
    preview = preview_placement(household, entry.template, start)
    choices = {clash.key: KEEP_BOTH for clash in preview.clashes}
    return apply_placement(preview, choices, actor)


def place_due_weeks(rotation: Rotation, today: datetime.date) -> list[RotationRun]:
    """Make the runs `rotation` needs on the household's date `today`, and return them.

    Started weeks with no run get result skipped (`skipped` stays false: that flag is the user's
    Skip). The due week is placed, or gets result failed with a reason if placement can't be made.
    A Callie row's due week starts its AI run instead (result draft waiting, or failed).
    """
    sync_callie_weeks(rotation, today)
    if not _pending(rotation, today):
        return []
    with transaction.atomic():
        # Lock order matches apply_placement: the household row first.
        household = (
            Household.objects.select_for_update()
            .select_related("owner")
            .get(pk=rotation.household_id)
        )
        rotation = Rotation.objects.get(pk=rotation.pk)  # reread under the lock
        # Keep both writes no History entry. A scheduled write: it works while the Owner is away.
        actor = Actor(household.owner, ChangeSource.MANUAL, system=True)
        runs = []
        for start, entry in _pending(rotation, today):
            run = RotationRun(rotation=rotation, week_start=start, entry=entry)
            if start <= today:
                run.result = RunResult.SKIPPED
            elif entry.is_callie:
                draft_week(household, run, entry)
            else:
                try:
                    with transaction.atomic():
                        run.meal_plan = _place(household, entry, start, actor)
                    run.result = RunResult.PLACED
                except (
                    EditError,
                    PlanValidationError,
                    StaleRevision,
                    ObjectDoesNotExist,
                    ValidationError,
                ) as error:
                    run.result, run.reason = RunResult.FAILED, _reason(error)
                except Exception:
                    logger.exception("Rotation %s: placing week %s failed", rotation.pk, start)
                    run.result, run.reason = RunResult.FAILED, UNEXPECTED
            run.save()
            runs.append(run)
        return runs


def place_rotation_weeks(now: datetime.datetime | None = None) -> list[RotationRun]:
    """Place every rotation that is on, each on its household's date at `now` (default: now).

    Safe to run any number of times: a week with a run is never touched again. One household's
    error is logged and doesn't stop the others.
    """
    now = now or timezone.now()
    runs = []
    # A rotation turned off still has its waiting Callie weeks brought up to date.
    waiting = Q(runs__result=RunResult.DRAFT_WAITING)
    rotations = Rotation.objects.filter(Q(is_on=True) | waiting).distinct()
    rotations = rotations.select_related("household").order_by("pk")
    for rotation in rotations:
        try:
            today = household_today(rotation.household, now)
            runs += place_due_weeks(rotation, today)
        except Exception:
            logger.exception("Rotation %s: placement stopped", rotation.pk)
    return runs
