"""Callie's tool plumbing for agent turns (docs/ai.md#tools).

- `CallieDeps` carries the household from the signed-in session (the model never supplies it),
  the actor, and the running turn. Tools read the household only from here.
- `callie_tools` is Callie's tool set. #31 adds the shared tools to it; the MCP server (#65)
  reuses them.
- A tool returns a `Step`: the plain words the chat shows, what a write `changed`, and data for
  the model.
- A read tool is registered with `reads`; MCP marks it read-only and lets a read-scope token
  call it. Heavy-work tools carry `HEAVY_WORK` metadata and stay off MCP. Anything else is a
  write (docs/ai.md#mcp-server).
- An asks-first tool is registered with `asks_first` and calls `ask(ctx, question)` after its
  checks pass. The first call pauses the turn with that question; the call runs for real only
  when the user confirms, and checks everything again then. A tool that asks only sometimes
  (skipping a week that already landed) is registered with `may_ask`. `ask(..., settings_url=)`
  makes the app's confirm step check the user's password (deleting the account, changing the
  login email); the password goes to the confirm view, never through the model. The URL is the
  Settings page that does the same thing by hand.
- A bad call is a `Refusal`: a retry whose message is JSON with an `error` code, a plain
  `message`, and details such as `current_revision`, so the model can fix the call and retry.
  `service` runs a service function on Django's thread and turns its errors into refusals.
- `owned` looks an ID up inside the household; a miss is a retry for the model, never a leak.
- `chat_tools` are in-app only (turn Undo); MCP never lists them.
- `StepToolset` wraps the tool sets for a turn: it checks the cancel flag before each call and
  logs every call on the run.
"""

import json
from dataclasses import dataclass
from typing import Any

import pydantic
from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.http import Http404
from pydantic import BaseModel
from pydantic_ai import ApprovalRequired, ModelRetry, RunContext
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset, WrapperToolset
from pydantic_core import to_jsonable_python

from accounts.models import Household
from accounts.scoping import get_for_household_or_404
from catalog.services.recipes import RecipeEditError
from planning.models import ChangeSource
from planning.services.batches import PlanValidationError
from planning.services.edits import Actor, EditError, NothingToUndo, StaleRevision

from .limits import callie_budget_left, plans_used_this_week, trial_left, weekly_budget
from .usage import log_tool_call
from .work import RunWork

ASKS_FIRST = {"asks_first": True}
MAY_ASK = {"may_ask": True}
READS = {"read_only": True}
HEAVY_WORK = {"heavy_work": True}


@dataclass
class CallieDeps:
    """`actor` is the signed-in owner. `agent` is the connected agent's name for MCP calls."""

    household: Household
    actor: Any = None
    work: RunWork | None = None
    caller: str = "Callie"
    agent: str | None = None

    def edit_actor(self):
        """Who plan edits are recorded as: Callie (with its run), or the connected agent."""
        if self.agent:
            return Actor(self.actor, ChangeSource.CONNECTED_AGENT, agent=self.agent)
        run = self.work.run if self.work else None
        return Actor(self.actor, ChangeSource.CALLIE, run=run)


class Step(BaseModel):
    """A tool's result. `summary` is the step in plain words ("Changed Tuesday dinner to tofu
    stir-fry"); `changed` names what a write touched ("plan", "shopping", "rotation"); `data` is
    what the model reads."""

    summary: str
    changed: list[str] = []
    data: dict[str, Any] = {}


# How many times the model may retry one tool after a refusal.
TOOL_RETRIES = 3

callie_tools: FunctionToolset[CallieDeps] = FunctionToolset(max_retries=TOOL_RETRIES)
# In-app only: tools that need the chat, like turn Undo.
chat_tools: FunctionToolset[CallieDeps] = FunctionToolset(max_retries=TOOL_RETRIES)
# Only with AI_MODEL=test, so the scripted test turn can pause without keys.
test_tools: FunctionToolset[CallieDeps] = FunctionToolset()


def reads(toolset: FunctionToolset[CallieDeps]):
    """Register a read tool: it changes nothing, so MCP marks it read-only."""
    return toolset.tool(metadata=READS)


def asks_first(toolset: FunctionToolset[CallieDeps]):
    """Register an asks-first tool. Its metadata marks it destructive for MCP (#65). It runs
    alone (`sequential`), so `StepToolset` can roll back anything it does before asking."""
    return toolset.tool(metadata=ASKS_FIRST, sequential=True)


def may_ask(toolset: FunctionToolset[CallieDeps]):
    """Register a write that asks first only in some cases. MCP marks it destructive too."""
    return toolset.tool(metadata=MAY_ASK, sequential=True)


def ask(ctx: RunContext[CallieDeps], question: str, *, settings_url: str = "") -> None:
    """Pause the turn for the user's yes, unless they already gave it for this call. With
    `settings_url`, the app's confirm step asks for the user's password too, and that Settings
    page is where the user can do it by hand instead."""
    if not ctx.tool_call_approved:
        metadata = {"question": question}
        if settings_url:
            metadata.update(password=True, settings_url=settings_url)
        raise ApprovalRequired(metadata=metadata)


# Refusal codes (docs/ai.md#the-agent).
NOT_FOUND = "not_found"
STALE_REVISION = "stale_revision"
INVALID = "invalid"
PLAN_ERROR = "plan_error"
FIRM_EXCLUSION = "firm_exclusion"
NOTHING_TO_UNDO = "nothing_to_undo"

UNKNOWN_ID = "Nothing with that ID in this household."
STALE = "The plan changed since you read it. Read it again and retry with its new revision."


class BreaksFirmExclusion(Exception):
    """An edit would break a firm exclusion. It is rolled back; `problems` say why."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


class Refusal(ModelRetry):
    """A tool call Python refused. The model gets `error` as JSON and can retry."""

    def __init__(self, code: str, message: str, **details: Any):
        self.error = {"error": code, "message": message, **details}
        super().__init__(json.dumps(self.error, default=str))


def _refusal(error: Exception) -> Refusal | None:
    match error:
        case ObjectDoesNotExist() | Http404():
            return Refusal(NOT_FOUND, UNKNOWN_ID)
        case StaleRevision():
            return Refusal(STALE_REVISION, STALE, current_revision=getattr(error, "current", None))
        case BreaksFirmExclusion():
            return Refusal(
                FIRM_EXCLUSION,
                "That breaks a firm exclusion, so it wasn't made. The user can still make it by "
                "hand.",
                problems=error.problems,
            )
        case NothingToUndo():
            return Refusal(NOTHING_TO_UNDO, str(error))
        case PlanValidationError():
            problems = [problem.message for problem in error.errors][:10]
            return Refusal(PLAN_ERROR, "That would leave the plan with errors.", problems=problems)
        case EditError() | RecipeEditError():
            return Refusal(INVALID, str(error))
        case ValidationError():
            return Refusal(INVALID, " ".join(error.messages))
        case pydantic.ValidationError():
            return Refusal(INVALID, " ".join(e["msg"] for e in error.errors()[:3]))
    return None


async def service(function, *args, **kwargs):
    """Run a service function on Django's thread. Its errors become refusals the model can act
    on; anything else is a real failure."""
    try:
        return await sync_to_async(function)(*args, **kwargs)
    except Exception as error:
        refusal = _refusal(error)
        if refusal is None:
            raise
        raise refusal from None


async def owned(ctx: RunContext[CallieDeps], model_or_queryset, *, via="household", **lookup):
    """The household's object, or a retry telling the model the ID is unknown."""
    try:
        return await sync_to_async(get_for_household_or_404)(
            model_or_queryset, ctx.deps.household, via=via, **lookup
        )
    except Http404:
        raise Refusal(NOT_FOUND, UNKNOWN_ID) from None


class AskSkipped(Exception):
    """An asks-first tool returned without calling `ask`. Its writes are rolled back and the
    turn fails."""


class StepToolset(WrapperToolset[CallieDeps]):
    """Checks the cancel flag before every call and logs every call on the run."""

    async def call_tool(self, name, tool_args, ctx, tool):
        work = ctx.deps.work
        if work is not None:
            await work.check_cancelled()
        try:
            if (tool.tool_def.metadata or {}).get("asks_first") and not ctx.tool_call_approved:
                result = await self._call_before_asking(name, tool_args, ctx, tool)
            else:
                result = await super().call_tool(name, tool_args, ctx, tool)
        except ApprovalRequired as asked:
            await self._log(ctx, name, tool_args, {"asked": (asked.metadata or {}).get("question")})
            raise
        except Refusal as refusal:
            await self._log(ctx, name, tool_args, refusal.error)
            raise
        except ModelRetry as retry:
            await self._log(ctx, name, tool_args, {"error": retry.message})
            raise
        if isinstance(result, Step):
            await self._log(ctx, name, tool_args, result.data, result.summary, result.changed)
        else:
            await self._log(ctx, name, tool_args, result, _words(name))
        return result

    async def _call_before_asking(self, name, tool_args, ctx, tool):
        """Run an asks-first call that has no yes yet inside one transaction that always rolls
        back. The tool should stop at `ask`; if it returns instead, nothing it wrote stays.
        Tools reach the database through `sync_to_async(thread_sensitive=True)`, so their
        queries share this connection and transaction."""
        atomic = transaction.atomic()
        await sync_to_async(atomic.__enter__)()
        try:
            await super().call_tool(name, tool_args, ctx, tool)
        except BaseException as error:
            await sync_to_async(atomic.__exit__)(type(error), error, error.__traceback__)
            raise
        await sync_to_async(transaction.set_rollback)(True)
        await sync_to_async(atomic.__exit__)(None, None, None)
        raise AskSkipped(f"{name} asks first but ran without asking.")

    async def _log(self, ctx, name, arguments, result, summary="", changed=()):
        work = ctx.deps.work
        if work is None:
            return
        await sync_to_async(log_tool_call)(
            work.run,
            tool=name,
            arguments=to_jsonable_python(arguments),
            result=to_jsonable_python(result),
            caller=ctx.deps.caller,
            summary=summary,
            changed=changed,
        )


def _words(name: str) -> str:
    return name.replace("_", " ").capitalize()


def turn_toolsets(test_mode: bool) -> list[AbstractToolset[CallieDeps]]:
    toolsets = [callie_tools, chat_tools, test_tools] if test_mode else [callie_tools, chat_tools]
    return [StepToolset(toolset) for toolset in toolsets]


# Tools


@reads(callie_tools)
async def read_usage_left(ctx: RunContext[CallieDeps]) -> Step:
    """How much of this week's Callie use is left: plans, and the chat budget as a percent. A
    household on the free trial also gets `free_trial`: plans and messages left, ever."""

    def usage():
        household = ctx.deps.household
        budget = weekly_budget()
        left = callie_budget_left(household)
        usage = {
            "plans_left": max(0, settings.AI_PLANS_PER_WEEK - plans_used_this_week(household)),
            "chat_budget_left_percent": int(left * 100 / budget) if budget else 0,
        }
        trial = trial_left(household)
        if trial is not None:
            usage["free_trial"] = {
                "plans_left": trial.plans_left,
                "messages_left": trial.turns_left,
            }
        return usage

    return Step(summary="Checked this week's usage", data=await sync_to_async(usage)())


@asks_first(test_tools)
async def confirm_test(ctx: RunContext[CallieDeps]) -> Step:
    """Test only: a step that asks first and changes nothing."""
    ask(ctx, "Run the confirm test step?")
    return Step(summary="Ran the confirm test step")
