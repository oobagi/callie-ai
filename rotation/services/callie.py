"""Callie rows in the rotation (docs/schedules.md#adding-plans, #results-and-review).

- A Callie row's week comes due like any other, a week ahead. The placement task (#42) calls
  `draft_week`, which starts a rotation run through `ai.runs.start_run(..., wait=True)` from the
  row's prompt, days, and meals. The run counts toward the weekly plan limit and queues behind
  the household's running AI job; a user-started run is still refused while it waits. The week
  reads "draft waiting" from then on. A run the limit refuses makes the week failed ("Weekly plan
  limit reached."), and Try again (`edits.retry_week`) reruns it if the limit allows.
- `sync_callie_weeks` brings waiting weeks up to date with their AI runs: a run that failed or
  was cancelled makes the week failed with its reason (it wrote no plan data), a discarded
  draft or a week that ended unapproved makes it "not approved". A draft shorter than the week
  is over once its last day passes, so it reads "not approved" then too, not a Review button
  that can't place anything. The placement task calls it every hour; pages call it before
  showing results.
- `approve_rotation_draft` saves the draft (`ai.drafts.save_draft`, so it joins Saved plans like
  any approved AI draft) and places it on its week, keeping both meals on every clash. Approving
  after the week started places only the days from today on. Approving twice places once.
- Don't skip on a week approved before its skip places the saved plan again (`land_approved`):
  no second AI run.
- A week whose draft was discarded can be tried again before it starts (`can_retry`), like a
  failed week: Callie drafts afresh.
- No library mode: nothing picks saved plans on its own.
"""

from __future__ import annotations

import datetime

import pydantic
from django.db import transaction

from accounts.models import Household
from accounts.scoping import acting_households
from ai.drafts import discard_draft, save_draft
from ai.limits import WEEKLY_PLANS, LimitReached
from ai.models import GenerationRun, RunKind, RunState
from ai.runs import start_run
from planning.models import ChangeSource, MealPlan, PlanTemplate
from planning.services.batches import PlanValidationError
from planning.services.edits import Actor, EditError
from planning.services.placement import KEEP_BOTH, apply_placement, preview_placement
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.weeks import household_today, week_end

_REASON = RotationRun._meta.get_field("reason").max_length
WEEKLY_LIMIT = "Weekly plan limit reached."
BAD_REQUEST = "Callie couldn't read this row's request. Remove it and add it again."
NO_DRAFT = "Callie couldn't make this week's plan."
DAYS_PASSED = "This plan's days have passed."
INVALID_PLAN = "This plan has problems to fix before it can be placed."
GONE = [RunState.FAILED, RunState.CANCELLED]
# AI run states that have a draft waiting or are still making one.
LIVE = [RunState.QUEUED, RunState.RUNNING, RunState.WAITING, RunState.READY]


def _request(entry: RotationEntry) -> dict:
    return {"days": entry.days, "meals": list(entry.meals), "prompt": entry.prompt}


def draft_week(household: Household, run: RotationRun, entry: RotationEntry) -> None:
    """Start the Callie run for a due week and set `run`'s result (not saved). Call inside the
    placement transaction, with the household row locked."""
    try:
        with transaction.atomic():
            ai_run = start_run(household, RunKind.ROTATION, _request(entry), wait=True)
    except LimitReached as error:
        reason = WEEKLY_LIMIT if error.limit == WEEKLY_PLANS else error.message
        run.result, run.reason = RunResult.FAILED, reason[:_REASON]
    except pydantic.ValidationError:
        run.result, run.reason = RunResult.FAILED, BAD_REQUEST
    else:
        run.generation_run, run.result = ai_run, RunResult.DRAFT_WAITING


def _last_day(run: RotationRun, ai_run: GenerationRun) -> datetime.date:
    """The last day a waiting week's draft can still land: its last plan day, or the week's
    Sunday if the draft runs the whole week (or isn't ready yet)."""
    end = week_end(run.week_start)
    draft = ai_run.draft if ai_run.state == RunState.READY else None
    if draft is None or draft.days < 1:
        return end
    return min(end, run.week_start + datetime.timedelta(days=draft.days - 1))


def _sync(run: RotationRun, today: datetime.date) -> bool:
    """Update one waiting week from its AI run. Returns whether it changed."""
    ai_run = run.generation_run
    if ai_run is None or ai_run.state in GONE:
        # Unlinked, so the failed week counts as undecided for row edits (#44), like any other.
        reason = (ai_run.error if ai_run else "") or NO_DRAFT
        run.result, run.reason, run.generation_run = RunResult.FAILED, reason[:_REASON], None
    elif ai_run.state == RunState.DISCARDED or week_end(run.week_start) < today:
        run.result = RunResult.NOT_APPROVED
    elif _last_day(run, ai_run) < today:
        run.result, run.reason = RunResult.NOT_APPROVED, DAYS_PASSED
    else:
        return False
    run.save(update_fields=["result", "reason", "generation_run", "updated_at"])
    return True


def sync_callie_weeks(rotation: Rotation, today: datetime.date | None = None) -> list[RotationRun]:
    """Update the rotation's "draft waiting" weeks from their AI runs and return those that
    changed. `today` is the household's date (default: now)."""
    waiting = rotation.runs.filter(result=RunResult.DRAFT_WAITING)
    if not waiting.exists():
        return []
    with transaction.atomic():
        household = Household.objects.select_for_update().get(pk=rotation.household_id)
        today = today or household_today(household)
        runs = waiting.select_for_update(of=("self",)).select_related("generation_run__draft")
        return [run for run in runs if _sync(run, today)]


def _from_today(plan: MealPlan, today: datetime.date) -> None:
    """Drop the days before `today` from a dated plan placed late. Meals left before the first
    cook date draw from a cook day added today."""
    plan.meals.filter(date__lt=today).delete()
    first_meal = plan.meals.order_by("date").values_list("date", flat=True).first()
    if first_meal is None:
        raise EditError(DAYS_PASSED)
    cook_dates = sorted(day for day in plan.cook_dates if day >= today)
    if not cook_dates or first_meal < cook_dates[0]:
        cook_dates.insert(0, today)
    end = plan.end_date
    plan.start_date, plan.days, plan.cook_dates = today, (end - today).days + 1, cook_dates
    plan.save(update_fields=["start_date", "days", "cook_dates", "updated_at"])
    rebuild_prep(plan)
    rebuild_shopping(plan)


def approve_rotation_draft(
    run: RotationRun, actor: Actor, *, today: datetime.date | None = None
) -> MealPlan:
    """Approve a Callie week's draft: save it and place it on that week. Returns the dated plan.

    `actor` is the owner approving. Approving after the week started places only the days from
    today on. A week already placed returns its plan. A skipped week is refused and its draft
    discarded. Raises `EditError` (or `DraftNotReady`) when there is nothing to approve or the
    week is over, plus what `save_draft` and placement raise; any of these changes nothing.
    """
    user = actor.user
    if user is None or not getattr(user, "is_authenticated", False):
        raise RotationRun.DoesNotExist("Week not found.")
    with transaction.atomic():
        households = Household.objects.select_for_update()
        household = households.filter(
            pk=run.rotation.household_id, pk__in=acting_households(user)
        ).first()
        if household is None:
            raise RotationRun.DoesNotExist("Week not found.")
        today = today or household_today(household)
        locked = (
            RotationRun.objects.select_for_update(of=("self",))
            .select_related("generation_run__draft", "meal_plan")
            .get(pk=run.pk, rotation__household=household)
        )
        ai_run = locked.generation_run
        if locked.result == RunResult.PLACED and locked.meal_plan_id:
            return locked.meal_plan
        if locked.skipped:
            if ai_run is not None and ai_run.state == RunState.READY:
                discard_draft(ai_run, actor)
        else:
            if locked.result == RunResult.DRAFT_WAITING:
                _sync(locked, today)  # its run failed or the week ended: refused below
            if locked.result != RunResult.DRAFT_WAITING:
                raise EditError(_not_waiting(locked, ai_run))
            template = save_draft(ai_run, actor)
            plan = _place(household, locked, template, actor)
            if today > locked.week_start:
                _from_today(plan, today)
            return plan
    # Outside the transaction, so the discard stands.
    raise EditError("This week is skipped.")


def _place(
    household: Household, run: RotationRun, template: PlanTemplate, actor: Actor
) -> MealPlan:
    """Place `template` on `run`'s week, keeping both meals on every clash, and mark the week
    placed."""
    preview = preview_placement(household, template, run.week_start)
    plan = apply_placement(preview, {c.key: KEEP_BOTH for c in preview.clashes}, actor)
    run.meal_plan, run.result, run.reason, run.skipped = plan, RunResult.PLACED, "", False
    run.save(update_fields=["meal_plan", "result", "reason", "skipped", "updated_at"])
    return plan


def land_approved(household: Household, run: RotationRun) -> MealPlan:
    """Don't skip on a Callie week whose draft was approved before the skip: place the plan it
    saved again, so the week reads placed and no second AI run starts. Call inside the edit's
    transaction with the household row locked, for a week that hasn't started. Raises
    `EditError` if the plan can't be placed; the caller's transaction then undoes the Don't
    skip."""
    actor = Actor(household.owner, ChangeSource.MANUAL, system=True)
    try:
        with transaction.atomic():
            return _place(household, run, run.generation_run.draft, actor)
    except PlanValidationError as error:
        raise EditError(INVALID_PLAN) from error


def can_retry(run: RotationRun, today: datetime.date) -> bool:
    """Whether Try again can rerun this week: it hasn't started, and it failed or its Callie
    draft was discarded."""
    if run.week_start <= today:
        return False
    if run.result == RunResult.FAILED:
        return True
    ai_run = run.generation_run
    return (
        run.result == RunResult.NOT_APPROVED
        and ai_run is not None
        and ai_run.state == RunState.DISCARDED
    )


def has_approved_plan(ai_run: GenerationRun | None) -> bool:
    """Whether a Callie week's AI run was approved and its saved plan is still there."""
    return ai_run is not None and ai_run.state == RunState.ACCEPTED and ai_run.draft_id is not None


def has_live_draft(ai_run: GenerationRun | None) -> bool:
    """Whether a Callie week's AI run has a draft waiting, or is still making one."""
    return ai_run is not None and not ai_run.cancel_requested and ai_run.state in LIVE


def _not_waiting(run: RotationRun, ai_run: GenerationRun | None) -> str:
    if run.result == RunResult.FAILED:
        return run.reason or NO_DRAFT
    if run.result == RunResult.NOT_APPROVED:
        if run.reason:
            return run.reason
        discarded = ai_run is not None and ai_run.state == RunState.DISCARDED
        return "This draft was discarded." if discarded else "This week is over."
    return "This week has no draft waiting."
