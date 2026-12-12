"""Household and per-run AI limits (docs/ai.md#limits). Every value comes from settings, except
the free trial's two counts below."""

import datetime
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from accounts.models import AIPlan, Household

from .models import PLAN_KINDS, UNCOUNTED_STATES, RunKind, RunState

ONE_JOB = "one_job"
WEEKLY_PLANS = "weekly_plans"
WEEKLY_BUDGET = "weekly_budget"
TRIAL_PLANS = "trial_plans"
TRIAL_TURNS = "trial_turns"

# The free trial, for the life of the household (Jaden's call, #209; 15 messages from #224).
# Demo households skip it.
TRIAL_PLAN_LIMIT = 1
TRIAL_TURN_LIMIT = 15


class LimitReached(Exception):
    """A household limit refused the run. `limit` names it; the message is for the user."""

    def __init__(self, limit: str, message: str):
        super().__init__(message)
        self.limit = limit
        self.message = message


def one_job_limit() -> LimitReached:
    return LimitReached(
        ONE_JOB, "Callie is already working on a request. Try again when it finishes."
    )


def weekly_plans_limit() -> LimitReached:
    plans = settings.AI_PLANS_PER_WEEK
    return LimitReached(WEEKLY_PLANS, f"You've used all {plans} plans this week. More on Monday.")


def weekly_budget_limit() -> LimitReached:
    return LimitReached(
        WEEKLY_BUDGET, "You've used this week's Callie budget. It resets on Monday."
    )


def trial_plans_limit() -> LimitReached:
    return LimitReached(TRIAL_PLANS, "You've used your free plan. You can still plan by hand.")


def trial_turns_limit() -> LimitReached:
    return LimitReached(
        TRIAL_TURNS,
        "You've used your free messages. You can still plan by hand.",
    )


def on_trial(household: Household) -> bool:
    return household.ai_plan != AIPlan.DEMO


FREE_RETRY_OF = "free_retry_of"


def _counted(runs):
    """Plan runs that count: everything but a failure or cancel before the first model request."""
    return runs.exclude(state__in=UNCOUNTED_STATES, requests=0)


def _trial_plan_runs(household: Household):
    return household.ai_runs.filter(kind__in=PLAN_KINDS).exclude(draft_meta__has_key="source")


def trial_plans_used(household: Household) -> int:
    """Plan runs that used the trial plan, ever. A run counts once it starts, the same as the
    weekly count: it gives the plan back only if it failed or was cancelled before its first
    model request. A counted free Retry (`free_retry_of`) shares the failed run's plan, so a
    model failure doesn't cost the trial; a retry that never reached the model lowers nothing,
    so failing and cancelling can't loop. Drafts built from a typed plan or reworked inside a
    turn aren't generations."""
    counted = _counted(_trial_plan_runs(household))
    return max(0, counted.count() - counted.filter(draft_meta__has_key=FREE_RETRY_OF).count())


def gets_free_retry(run) -> bool:
    """Whether Retry of `run` is free on the trial. Only the run that used a trial plan gets one
    (one of the household's first TRIAL_PLAN_LIMIT counted plan runs, not a free retry itself),
    only after it failed past its first model request, and only while no earlier free retry of
    it counted. Demo households have no trial, so their failures follow the weekly rule."""
    household = run.household
    if not on_trial(household) or run.kind not in PLAN_KINDS:
        return False
    if run.state != RunState.FAILED or run.requests == 0:
        return False
    if FREE_RETRY_OF in (run.draft_meta or {}):
        return False
    firsts = (
        _counted(_trial_plan_runs(household))
        .exclude(draft_meta__has_key=FREE_RETRY_OF)
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)[:TRIAL_PLAN_LIMIT]
    )
    if run.pk not in list(firsts):
        return False
    retries = household.ai_runs.filter(**{f"draft_meta__{FREE_RETRY_OF}": run.pk})
    return not _counted(retries).exists()


def trial_turns_used(household: Household) -> int:
    """Chat turns that used a trial message, ever. One turn is one message however many model
    calls, confirmations, or reworks it runs. A turn that failed or was cancelled before its
    first model request gives it back."""
    return (
        household.ai_runs.filter(kind=RunKind.AGENT_TURN)
        .exclude(state__in=UNCOUNTED_STATES, requests=0)
        .count()
    )


@dataclass(frozen=True)
class Trial:
    plans_left: int
    turns_left: int
    plans: int = TRIAL_PLAN_LIMIT
    turns: int = TRIAL_TURN_LIMIT

    @property
    def summary(self) -> str:
        """ "1 plan and 15 messages left in your free trial", for the UI."""
        plans = f"{self.plans_left} plan{'' if self.plans_left == 1 else 's'}"
        turns = f"{self.turns_left} message{'' if self.turns_left == 1 else 's'}"
        return f"{plans} and {turns} left in your free trial"


def trial_left(household: Household) -> Trial | None:
    """What's left of the household's free trial, or None for a demo household."""
    if not on_trial(household):
        return None
    return Trial(
        plans_left=max(0, TRIAL_PLAN_LIMIT - trial_plans_used(household)),
        turns_left=max(0, TRIAL_TURN_LIMIT - trial_turns_used(household)),
        plans=TRIAL_PLAN_LIMIT,
        turns=TRIAL_TURN_LIMIT,
    )


def check_trial(household: Household, kind: str, *, free_retry: bool = False) -> None:
    """Raise the trial limit a new run of `kind` would pass. Call with the household row locked
    (`start_run`), so two starts at once can't both take the last one. A failed run's free
    Retry (`gets_free_retry`) passes; it shares the failed run's plan."""
    if not on_trial(household):
        return
    if kind in PLAN_KINDS and not free_retry and trial_plans_used(household) >= TRIAL_PLAN_LIMIT:
        raise trial_plans_limit()
    if kind == RunKind.AGENT_TURN and trial_turns_used(household) >= TRIAL_TURN_LIMIT:
        raise trial_turns_limit()


def week_start(household: Household, now: datetime.datetime | None = None) -> datetime.date:
    """The Monday of the household-local week that contains `now`."""
    try:
        zone = ZoneInfo(household.timezone)
    except ZoneInfoNotFoundError, ValueError:
        zone = datetime.UTC
    today = (now or timezone.now()).astimezone(zone).date()
    return today - datetime.timedelta(days=today.weekday())


def plans_used_this_week(household: Household, now: datetime.datetime | None = None) -> int:
    """Plan runs started this week. A failed or cancelled run gives its plan back only if it
    never made a model request, so cancelling or failing late can't buy unlimited model spend.
    Drafts built from a typed plan or reworked inside a turn (`draft_meta["source"]`) aren't
    generations, so they don't count."""
    return (
        household.ai_runs.filter(kind__in=PLAN_KINDS, week_start=week_start(household, now))
        .exclude(state__in=UNCOUNTED_STATES, requests=0)
        .exclude(draft_meta__has_key="source")
        .count()
    )


def weekly_budget() -> Decimal:
    """The weekly Callie budget in USD for chat turns and reworks."""
    return Decimal(settings.AI_WEEKLY_BUDGET_USD)


def callie_budget_left(household: Household, now: datetime.datetime | None = None) -> Decimal:
    """USD left in this week's Callie budget, never below zero. Agent turns spend it (a rework
    runs inside a turn, so its cost lands on the turn). `start_run` refuses a turn at zero, and
    Settings shows `left / weekly_budget()` as its meter, so both read this one function."""
    spent = household.ai_runs.filter(
        kind=RunKind.AGENT_TURN, week_start=week_start(household, now)
    ).aggregate(spent=Sum("cost"))["spent"] or Decimal(0)
    return max(Decimal(0), weekly_budget() - spent)


@dataclass(frozen=True)
class UsageSnapshot:
    """What a household has used and has left. The Callie panel and both Settings views read
    this one snapshot, so their counts agree."""

    plans_used: int  # plan runs this week
    plans_per_week: int
    budget: Decimal  # this week's Callie budget, USD
    budget_left: Decimal
    trial: Trial | None  # None for a demo household


def usage_snapshot(household: Household) -> UsageSnapshot:
    return UsageSnapshot(
        plans_used=plans_used_this_week(household),
        plans_per_week=settings.AI_PLANS_PER_WEEK,
        budget=weekly_budget(),
        budget_left=callie_budget_left(household),
        trial=trial_left(household),
    )


def usage_limits(kind: str, used=None) -> UsageLimits:
    """PydanticAI's usage limits for one run. A generation run caps requests and output tokens
    (each response gets at most AI_RUN_MAX_OUTPUT_TOKENS); an agent turn caps requests, tool
    calls, and total tokens (each response gets at most AI_TURN_MAX_OUTPUT_TOKENS).

    `used` is the run as recorded so far. A turn resumed after a confirmation gets only what its
    earlier legs left, so the caps hold for the whole turn."""
    requests = getattr(used, "requests", 0)
    tool_calls = getattr(used, "tool_call_count", 0)
    tokens = getattr(used, "input_tokens", 0) + getattr(used, "output_tokens", 0)
    if kind == RunKind.AGENT_TURN:
        return UsageLimits(
            request_limit=max(0, settings.AI_TURN_REQUEST_LIMIT - requests),
            tool_calls_limit=max(0, settings.AI_TURN_TOOL_CALLS_LIMIT - tool_calls),
            total_tokens_limit=max(0, settings.AI_TURN_TOKEN_LIMIT - tokens),
        )
    return UsageLimits(
        request_limit=max(0, settings.AI_RUN_REQUEST_LIMIT - requests),
        output_tokens_limit=settings.AI_RUN_REQUEST_LIMIT * settings.AI_RUN_MAX_OUTPUT_TOKENS,
    )


def model_settings(kind: str) -> ModelSettings:
    if kind == RunKind.AGENT_TURN:
        return ModelSettings(max_tokens=settings.AI_TURN_MAX_OUTPUT_TOKENS)
    return ModelSettings(max_tokens=settings.AI_RUN_MAX_OUTPUT_TOKENS)


def timeout_seconds(kind: str) -> int:
    """One overall timeout per run. Both stay under the worker's stop timeout."""
    if kind == RunKind.AGENT_TURN:
        return settings.AI_TURN_TIMEOUT_SECONDS
    return settings.AI_RUN_TIMEOUT_SECONDS
