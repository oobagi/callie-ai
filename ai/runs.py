"""Starting, finding, and cancelling AI runs (docs/ai.md#jobs, docs/ai.md#limits).

`start_run` is the only way a run begins. It locks the household's row, so concurrent starts for
one household check the limits one at a time and can't both pass:

- one AI job at a time: a second request is refused while one is queued or running;
- AI_PLANS_PER_WEEK plan runs per household-local week;
- the weekly Callie budget for agent turns (`callie_budget_left`);
- the free trial: TRIAL_PLAN_LIMIT plans and TRIAL_TURN_LIMIT chat turns for the life of the
  household, unless it's a demo household (`check_trial`).

`wait=True` (rotation weeks) skips the first check and queues behind the running job instead;
the weekly plan limit and the trial still apply. The job is deferred in the same transaction, with
procrastinate's per-household `lock`, so jobs for one household never run side by side.
"""

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from procrastinate.contrib.django import app
from procrastinate.exceptions import AlreadyEnqueued
from pydantic import BaseModel

from accounts.models import Household
from accounts.scoping import Action, can, get_for_household_or_404, role_in

from .limits import (
    FREE_RETRY_OF,
    LimitReached,
    callie_budget_left,
    check_trial,
    gets_free_retry,
    one_job_limit,
    plans_used_this_week,
    week_start,
    weekly_budget_limit,
    weekly_plans_limit,
)
from .models import ACTIVE_STATES, PLAN_KINDS, Conversation, GenerationRun, RunKind, RunState
from .requests import PlanRequest
from .tasks import household_lock, run_ai_job

__all__ = ["LimitReached", "cancel_run", "get_run", "queue_job", "start_run"]


def start_run(
    household: Household,
    kind: str,
    request: BaseModel | dict | None = None,
    *,
    actor=None,
    wait: bool = False,
    conversation: Conversation | None = None,
    retry_of: GenerationRun | None = None,
) -> GenerationRun:
    """Queue a run and return it. Raises `LimitReached` naming the limit that refused it.

    Plan kinds take a `PlanRequest` (or its dict). `actor` is the signed-in Owner or Adult;
    scheduled runs pass none. Agent turns name their `conversation` (`ai.turns.start_turn`).
    Retry names the failed run it repeats (`retry_of`); its first Retry is free on the trial.
    """
    kind = RunKind(kind)
    if kind in PLAN_KINDS:
        request = PlanRequest.model_validate(request)
    if isinstance(request, BaseModel):
        request = request.model_dump(mode="json")
    if actor is not None and not can(role_in(actor, household), Action.EDIT):
        raise PermissionDenied("Only the household's owner or an adult can start a run.")
    if conversation is not None and (
        kind != RunKind.AGENT_TURN or conversation.household_id != household.pk
    ):
        raise PermissionDenied("That chat belongs to another household.")
    try:
        with transaction.atomic():
            # Read the plan fresh under the lock: `grant_demo_ai` may have changed it.
            locked = Household.objects.select_for_update().filter(pk=household.pk).first()
            household = locked or household
            if not wait and household.ai_runs.filter(state__in=ACTIVE_STATES).exists():
                raise one_job_limit()
            if kind in PLAN_KINDS and plans_used_this_week(household) >= settings.AI_PLANS_PER_WEEK:
                raise weekly_plans_limit()
            if kind == RunKind.AGENT_TURN and callie_budget_left(household) <= 0:
                raise weekly_budget_limit()
            free_retry = (
                retry_of is not None
                and retry_of.household_id == household.pk
                and gets_free_retry(GenerationRun.objects.get(pk=retry_of.pk))
            )
            check_trial(household, kind, free_retry=free_retry)
            run = GenerationRun.objects.create(
                household=household,
                actor=actor,
                kind=kind,
                request=request or {},
                waits_for_slot=wait,
                week_start=week_start(household),
                conversation=conversation,
                draft_meta={FREE_RETRY_OF: retry_of.pk} if free_retry else {},
            )
            queue_job(run)
    except AlreadyEnqueued:
        raise one_job_limit() from None
    return run


def queue_job(run: GenerationRun) -> None:
    """Defer the run's job under the household lock. Call inside the transaction that queued
    the run. Raises procrastinate's `AlreadyEnqueued` if the household's slot is taken."""
    lock = household_lock(run.household_id)
    run.job_id = run_ai_job.configure(
        lock=lock, queueing_lock=None if run.waits_for_slot else lock
    ).defer(run_id=run.pk)
    run.save(update_fields=["job_id"])


def get_run(household: Household, run_id) -> GenerationRun:
    """The household's run, or Http404. Pages find runs only this way, never by job ID."""
    return get_for_household_or_404(GenerationRun, household, pk=run_id)


def cancel_run(run: GenerationRun) -> GenerationRun:
    """Cancel a run. A queued or paused run ends now; a running one stops at its next check
    (before a tool call or the final save). A finished run is left alone."""
    with transaction.atomic():
        locked = GenerationRun.objects.select_for_update().get(pk=run.pk)
        if locked.state in (RunState.QUEUED, RunState.WAITING):
            locked.cancel_requested = True
            locked.state = RunState.CANCELLED
            locked.finished_at = timezone.now()
            locked.save(update_fields=["cancel_requested", "state", "finished_at"])
            if locked.job_id:
                # Only a job still waiting is cancelled; one a worker took sees the state.
                app.job_manager.cancel_job_by_id(locked.job_id)
        elif locked.state == RunState.RUNNING:
            locked.cancel_requested = True
            locked.save(update_fields=["cancel_requested"])
    return locked
