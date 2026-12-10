"""Household and per-run AI limits (docs/ai.md#limits). Every value comes from settings."""

import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from accounts.models import Household

from .models import PLAN_KINDS, UNCOUNTED_STATES, RunKind

ONE_JOB = "one_job"
WEEKLY_PLANS = "weekly_plans"
WEEKLY_BUDGET = "weekly_budget"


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
