"""Running one AI run in the worker: the runner registry and `execute_run`.

Each kind has a runner, an async function that does the model work and returns an `Outcome`.
Generation (#57) registers the plan kinds; agent turns (#64) register theirs:

    @register_runner(RunKind.NEW_PLAN, RunKind.ROTATION)
    async def generate(work: RunWork) -> Outcome:
        result = await work.run_agent(agent, prompt)
        return Outcome(save=lambda run: ...)  # writes the draft

`execute_run` takes the run from queued to running, runs the runner under one overall timeout,
records usage (even when the run fails), then ends the run ready (done for a turn), failed, or
cancelled. Nothing is written until the end: the final save locks the run, checks the cancel
flag, rechecks the actor and household, and calls `Outcome.save` in the same transaction.

So a run is safe to retry. If a worker is killed mid-run, `retry_stalled_jobs` requeues the job
and the run starts over from running. Agent turns are the exception: their tool writes land as
they go, so a turn that already logged a write ends failed instead of starting over. A worker
that gets SIGTERM lets the run finish, and every run ends within its timeout (120 s at most);
the deploy's stop timeout must be longer.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from asgiref.sync import async_to_sync, sync_to_async
from django.db import transaction
from django.utils import timezone
from pydantic_ai import Agent
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.usage import RunUsage

from accounts.scoping import Action, can, role_in

from .limits import model_settings, timeout_seconds, usage_limits
from .models import ACTIVE_STATES, GenerationRun, RunKind, RunState
from .usage import record_usage

logger = logging.getLogger(__name__)

TOO_LONG = "Callie took too long and stopped. Nothing was saved."
OVER_LIMIT = "Callie hit this run's usage limit and stopped. Nothing was saved."
WENT_WRONG = "Something went wrong. Nothing was saved."
NOT_OWNER = "The account that started this can no longer edit the household."
# A turn's writes land as it goes, so its errors don't say "Nothing was saved"; the chat lists
# what did land instead.
TURN_ERRORS = {
    TOO_LONG: "Callie took too long and stopped.",
    OVER_LIMIT: "Callie hit this turn's usage limit and stopped.",
    WENT_WRONG: "Something went wrong.",
}


class RunCancelled(Exception):
    """The user cancelled the run. Raised at the next check, before any tool call or save."""


class RunFailed(Exception):
    """A runner (or its save) found a problem. The run fails with this message."""


@dataclass
class Outcome:
    """What a runner made. `save` runs inside the final transaction, after the cancel and
    ownership checks; it writes the draft and sets `run.draft` and `run.draft_meta` (a turn sets
    `run.reply` or `run.pending_confirmation`). `state` defaults to ready for a generation and
    done for an agent turn; a turn that needs a yes ends at waiting."""

    save: Callable[[GenerationRun], None] | None = None
    state: str | None = None


@dataclass
class RunWork:
    """The running run, its accumulated usage, and helpers for runners."""

    run: GenerationRun
    usage: RunUsage = field(default_factory=RunUsage)
    model_names: list[str] = field(default_factory=list)

    @property
    def request(self) -> dict:
        return self.run.request

    async def check_cancelled(self) -> None:
        """Raise `RunCancelled` if the user asked to cancel. Call before each tool call."""
        if await sync_to_async(_cancel_requested)(self.run.pk):
            raise RunCancelled

    async def run_agent(self, agent: Agent, prompt: str, **options: Any):
        """Run `agent` under this run's usage limits, adding to its usage."""
        await self.check_cancelled()
        name = getattr(agent.model, "model_name", agent.model)
        if name and name not in self.model_names:
            self.model_names.append(str(name))
        options.setdefault("model_settings", model_settings(self.run.kind))
        limits = usage_limits(self.run.kind, used=self.run)
        return await agent.run(prompt, usage=self.usage, usage_limits=limits, **options)


Runner = Callable[[RunWork], Awaitable[Outcome | None]]
RUNNERS: dict[str, Runner] = {}


def register_runner(*kinds: str) -> Callable[[Runner], Runner]:
    def register(runner: Runner) -> Runner:
        for kind in kinds:
            RUNNERS[RunKind(kind)] = runner
        return runner

    return register


def _cancel_requested(run_id: int) -> bool:
    """True once the user cancels, or once the run is gone (its household was deleted)."""
    return not GenerationRun.objects.filter(pk=run_id, cancel_requested=False).exists()


def _owner_problem(run: GenerationRun) -> str:
    """Recheck that whoever started the run may still edit its household (Owner or Adult)."""
    if run.actor_id is None:
        return ""
    if not can(role_in(run.actor, run.household), Action.EDIT):
        return NOT_OWNER
    return ""


END_FIELDS = [
    "state",
    "error",
    "finished_at",
    "latency_ms",
    "draft",
    "draft_meta",
    "reply",
    "pending_confirmation",
]


def _end(run: GenerationRun, state: str, error: str = "") -> None:
    """Set a final state, or pause a turn at waiting for confirmation. Call inside a transaction
    that holds the run's row lock. A turn resumed after a confirmation adds its second leg's
    latency to the first."""
    now = timezone.now()
    run.state = state
    run.error = error
    run.finished_at = None if state == RunState.WAITING else now
    if run.started_at:
        leg = int((now - run.started_at).total_seconds() * 1000)
        run.latency_ms = (run.latency_ms or 0) + leg
    run.save(update_fields=END_FIELDS)


def _locked(run_id: int) -> GenerationRun | None:
    return GenerationRun.objects.select_for_update().filter(pk=run_id).first()


def _turn_wrote(run: GenerationRun) -> bool:
    return run.kind == RunKind.AGENT_TURN and any(call.get("changed") for call in run.tool_calls)


def _claim(run_id: int) -> GenerationRun | None:
    """Move a queued run (or a running one a dead worker left) to running. A turn a dead worker
    left after one of its writes landed ends failed instead of starting over."""
    with transaction.atomic():
        run = _locked(run_id)
        if run is None or run.state not in ACTIVE_STATES:
            return None
        if run.cancel_requested:
            _end(run, RunState.CANCELLED)
            return None
        if problem := _owner_problem(run):
            _end(run, RunState.FAILED, problem)
            return None
        if run.state == RunState.RUNNING and _turn_wrote(run):
            # A dead worker left this turn after a write landed. Running the message again
            # would repeat that write, so the turn ends here and lists what landed.
            _end(run, RunState.FAILED, TURN_ERRORS[WENT_WRONG])
            return None
        run.state = RunState.RUNNING
        run.started_at = timezone.now()
        run.save(update_fields=["state", "started_at"])
    return run


def _fail(run_id: int, state: str, error: str = "") -> None:
    with transaction.atomic():
        run = _locked(run_id)
        if run is not None and run.state == RunState.RUNNING:
            _end(run, state, error)


def fail_if_active(run_id: int) -> None:
    """End a run the job left queued or running after an unexpected error, so the household
    is not locked out of AI by a run that will never finish."""
    with transaction.atomic():
        run = _locked(run_id)
        if run is not None and run.state in ACTIVE_STATES:
            turn = run.kind == RunKind.AGENT_TURN
            _end(run, RunState.FAILED, TURN_ERRORS[WENT_WRONG] if turn else WENT_WRONG)


def _finish(run_id: int, outcome: Outcome | None) -> None:
    """Save the result, unless the run was cancelled or its owner changed meanwhile."""
    with transaction.atomic():
        run = _locked(run_id)
        if run is None or run.state != RunState.RUNNING:
            return
        if run.cancel_requested:
            _end(run, RunState.CANCELLED)
            return
        if problem := _owner_problem(run):
            _end(run, RunState.FAILED, problem)
            return
        outcome = outcome or Outcome()
        if outcome.save is not None:
            outcome.save(run)
        done = RunState.DONE if run.kind == RunKind.AGENT_TURN else RunState.READY
        _end(run, outcome.state or done)


async def _run_with_timeout(runner: Runner, work: RunWork) -> Outcome | None:
    # async_to_sync runs database calls made through sync_to_async back on this thread, so the
    # runner shares the task's database connection.
    return await asyncio.wait_for(runner(work), timeout_seconds(work.run.kind))


def execute_run(run_id: int) -> None:
    """Run one queued run to its end. The worker task calls this."""
    run = _claim(run_id)
    if run is None:
        return
    work = RunWork(run)
    try:
        runner = RUNNERS[run.kind]
        outcome = async_to_sync(_run_with_timeout)(runner, work)
    except RunCancelled:
        ending = (RunState.CANCELLED, "")
    except RunFailed as error:
        ending = (RunState.FAILED, str(error))
    except TimeoutError:
        ending = (RunState.FAILED, TOO_LONG)
    except UsageLimitExceeded as error:
        logger.info("Run %s over its usage limit: %s", run_id, error)
        ending = (RunState.FAILED, OVER_LIMIT)
    except Exception:
        logger.exception("Run %s failed", run_id)
        ending = (RunState.FAILED, WENT_WRONG)
    else:
        ending = None
    record_usage(run, work.usage, model_names=work.model_names)
    if ending is not None:
        state, error = ending
        if run.kind == RunKind.AGENT_TURN:
            error = TURN_ERRORS.get(error, error)
        _fail(run_id, state, error)
        return
    try:
        _finish(run_id, outcome)
    except RunFailed as error:
        _fail(run_id, RunState.FAILED, str(error))
    except Exception:
        logger.exception("Run %s failed while saving", run_id)
        error = TURN_ERRORS[WENT_WRONG] if run.kind == RunKind.AGENT_TURN else WENT_WRONG
        _fail(run_id, RunState.FAILED, error)
