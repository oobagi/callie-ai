"""Starting, running, and cancelling AI runs (#27): household limits, the worker task, usage
records, and the household-scoped status views. Models are PydanticAI's TestModel or a scripted
FunctionModel; nothing reaches a provider."""

import asyncio
import datetime
import threading
import time
from decimal import Decimal

import pytest
from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RunUsage

from ai import work
from ai.agents import SlowModel, make_agent
from ai.limits import ONE_JOB, WEEKLY_PLANS, LimitReached, plans_used_this_week, week_start
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import cancel_run, start_run
from ai.usage import log_tool_call, record_usage
from ai.work import (
    NOT_OWNER,
    OVER_LIMIT,
    TOO_LONG,
    TURN_ERRORS,
    WENT_WRONG,
    Outcome,
    execute_run,
)
from planning.models import PlanTemplate

from .conftest import make_household

REQUEST = PlanRequest(days=3, meals=["dinner"], prompt="Quick dinners")


def run_worker():
    """Run a worker in this process until the queue is empty."""
    with app.replace_connector(app.connector.get_worker_connector()):
        app.run_worker(wait=False, install_signal_handlers=False, listen_notify=False)


@pytest.fixture
def runner(monkeypatch):
    """Install a runner for every kind. Returns a setter: `runner(async_fn)`."""

    def install(fn):
        for kind in RunKind.values:
            monkeypatch.setitem(work.RUNNERS, kind, fn)
        return fn

    return install


async def plain_agent(run_work):
    agent = make_agent("test-plan", plan=True)
    await run_work.run_agent(agent, "Plan dinners")
    return Outcome()


def refresh(run):
    run.refresh_from_db()
    return run


def end(run, state):
    """Set a run's state as if a worker had run its job."""
    GenerationRun.objects.filter(pk=run.pk).update(state=state)
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")


# Starting a run and its limits


@pytest.mark.django_db
def test_start_run_queues_a_job_under_the_household_lock(home):
    run = start_run(home, RunKind.NEW_PLAN, REQUEST, actor=home.owner)
    assert run.state == RunState.QUEUED
    assert run.request["prompt"] == "Quick dinners"
    assert run.week_start.isoweekday() == 1
    job = ProcrastinateJob.objects.get(pk=run.job_id)
    assert (job.task_name, job.status, job.args) == ("ai.run", "todo", {"run_id": run.pk})
    assert job.lock == job.queueing_lock == f"ai-household-{home.pk}"


@pytest.mark.django_db
def test_second_request_is_refused_while_one_is_queued_or_running(home, other):
    first = start_run(home, RunKind.NEW_PLAN, REQUEST)
    with pytest.raises(LimitReached) as refused:
        start_run(home, RunKind.AGENT_TURN, {"text": "Swap Tuesday"})
    assert refused.value.limit == ONE_JOB
    assert "already working" in refused.value.message
    GenerationRun.objects.filter(pk=first.pk).update(state=RunState.RUNNING)
    with pytest.raises(LimitReached):
        start_run(home, RunKind.NEW_PLAN, REQUEST)
    # Another household is not affected; a finished run frees the slot.
    start_run(other, RunKind.NEW_PLAN, REQUEST)
    end(first, RunState.READY)
    start_run(home, RunKind.AGENT_TURN, {"text": "Swap Tuesday"})


@pytest.mark.django_db
def test_sixth_plan_of_the_week_is_refused(home):
    for _ in range(5):
        run = start_run(home, RunKind.NEW_PLAN, REQUEST)
        end(run, RunState.READY)
    assert plans_used_this_week(home) == 5
    with pytest.raises(LimitReached) as refused:
        start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert refused.value.limit == WEEKLY_PLANS
    assert "all 5 plans" in refused.value.message
    with pytest.raises(LimitReached):
        start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    # Agent turns don't use plans.
    start_run(home, RunKind.AGENT_TURN, {"text": "hi"})


@pytest.mark.django_db
def test_failed_and_cancelled_runs_give_their_plan_back(home):
    for state in (RunState.FAILED, RunState.CANCELLED, RunState.DISCARDED):
        run = start_run(home, RunKind.NEW_PLAN, REQUEST)
        end(run, state)
    assert plans_used_this_week(home) == 1


@pytest.mark.django_db
def test_failed_or_cancelled_run_that_called_the_model_still_counts(home):
    for state in (RunState.FAILED, RunState.CANCELLED):
        run = start_run(home, RunKind.NEW_PLAN, REQUEST)
        GenerationRun.objects.filter(pk=run.pk).update(requests=1)
        end(refresh(run), state)
    assert plans_used_this_week(home) == 2


@pytest.mark.django_db
@override_settings(AI_PLANS_PER_WEEK=2)
def test_plan_limit_comes_from_settings(home):
    for _ in range(2):
        start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    with pytest.raises(LimitReached):
        start_run(home, RunKind.ROTATION, REQUEST, wait=True)


@pytest.mark.django_db
def test_week_resets_monday_in_the_household_timezone(home):
    sunday_night = datetime.datetime(2026, 12, 21, 7, 30, tzinfo=datetime.UTC)  # Sun 23:30 LA
    assert week_start(home, sunday_night) == datetime.date(2026, 12, 14)
    monday_morning = datetime.datetime(2026, 12, 21, 8, 30, tzinfo=datetime.UTC)  # Mon 00:30 LA
    assert week_start(home, monday_morning) == datetime.date(2026, 12, 21)
    GenerationRun.objects.create(
        household=home, kind=RunKind.NEW_PLAN, state=RunState.READY, week_start=week_start(home)
    )
    last_week = datetime.timedelta(days=7)
    assert plans_used_this_week(home, datetime.datetime.now(datetime.UTC) - last_week) == 0


@pytest.mark.django_db
def test_wait_queues_behind_the_running_job(home):
    first = start_run(home, RunKind.NEW_PLAN, REQUEST)
    waiting = start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    also = start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    assert {first.state, waiting.state, also.state} == {RunState.QUEUED}
    job = ProcrastinateJob.objects.get(pk=waiting.job_id)
    assert job.lock == f"ai-household-{home.pk}"
    assert job.queueing_lock is None
    # A user-started run is still refused while a scheduled one waits.
    end(first, RunState.READY)
    with pytest.raises(LimitReached):
        start_run(home, RunKind.NEW_PLAN, REQUEST)


@pytest.mark.django_db
def test_only_the_owner_starts_runs(home, other):
    with pytest.raises(PermissionDenied):
        start_run(home, RunKind.NEW_PLAN, REQUEST, actor=other.owner)
    assert not GenerationRun.objects.exists()


@pytest.mark.django_db
def test_plan_runs_need_a_valid_plan_request(home):
    with pytest.raises(ValueError):
        start_run(home, RunKind.NEW_PLAN, {"days": 9, "meals": ["dinner"]})
    assert not GenerationRun.objects.exists()


def race(count, start):
    """Call `start` from `count` threads at once. Returns (runs, refusals)."""
    barrier = threading.Barrier(count)
    runs, refusals = [], []

    def go():
        try:
            barrier.wait()
            runs.append(start())
        except LimitReached as error:
            refusals.append(error.limit)
        finally:
            connection.close()

    threads = [threading.Thread(target=go) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return runs, refusals


@pytest.mark.django_db(transaction=True)
def test_concurrent_requests_start_one_run(home):
    runs, refusals = race(4, lambda: start_run(home, RunKind.NEW_PLAN, REQUEST))
    assert len(runs) == 1
    assert refusals == [ONE_JOB] * 3
    assert GenerationRun.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_rotation_runs_cant_pass_the_plan_limit(home):
    for _ in range(4):
        start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    runs, refusals = race(3, lambda: start_run(home, RunKind.ROTATION, REQUEST, wait=True))
    assert len(runs) == 1
    assert refusals == [WEEKLY_PLANS] * 2
    assert plans_used_this_week(home) == 5


# Running a run


@pytest.mark.django_db(transaction=True)
def test_worker_runs_queued_ready_with_usage(home, runner):
    runner(plain_agent)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST, actor=home.owner)

    run_worker()

    run = refresh(run)
    assert run.state == RunState.READY
    assert run.error == ""
    assert run.requests == 1
    assert run.input_tokens > 0 and run.output_tokens > 0
    assert run.cost == Decimal(0)  # The test model is free.
    assert run.model_names == ["test"]
    assert run.latency_ms is not None
    assert run.started_at <= run.finished_at
    assert ProcrastinateJob.objects.get(pk=run.job_id).status == "succeeded"


@pytest.mark.django_db(transaction=True)
def test_household_jobs_run_one_at_a_time(home, runner):
    running = []

    async def overlapping(run_work):
        running.append(run_work.run.pk)
        assert len(running) == 1
        await asyncio.sleep(0.05)
        running.pop()
        return Outcome()

    runner(overlapping)
    first = start_run(home, RunKind.NEW_PLAN, REQUEST)
    second = start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    # Two workers at once: the second job waits for the first to finish.
    for _ in range(3):
        with app.replace_connector(app.connector.get_worker_connector()):
            app.run_worker(
                wait=False, install_signal_handlers=False, listen_notify=False, concurrency=2
            )
    assert {refresh(first).state, refresh(second).state} == {RunState.READY}


@pytest.mark.django_db(transaction=True)
def test_outcome_saves_the_draft(home, runner):
    async def drafts(run_work):
        await run_work.run_agent(make_agent("test-plan", plan=True), "Plan")

        def save(run):
            run.draft = PlanTemplate.objects.create(household=run.household, days=3, is_draft=True)
            run.draft_meta = {"recipes": [], "ingredients": []}

        return Outcome(save=save)

    runner(drafts)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    run = refresh(run)
    assert run.state == RunState.READY
    assert run.draft.is_draft and run.draft.household == home
    assert run.draft_meta == {"recipes": [], "ingredients": []}


@pytest.mark.django_db(transaction=True)
def test_agent_turn_ends_done(home, runner):
    runner(plain_agent)
    run = start_run(home, RunKind.AGENT_TURN, {"text": "hi"})
    execute_run(run.pk)
    assert refresh(run).state == RunState.DONE


@pytest.mark.django_db(transaction=True)
def test_per_agent_function_model_runs_in_test_mode(home, runner):
    def scripted(messages, info):
        return ModelResponse(parts=[TextPart("A scripted plan")])

    outputs = []

    async def uses_function_model(run_work):
        agent = make_agent("scripted", plan=True, test_model=FunctionModel(scripted))
        result = await run_work.run_agent(agent, "Plan")
        outputs.append(result.output)
        return Outcome()

    runner(uses_function_model)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    assert outputs == ["A scripted plan"]
    assert refresh(run).model_names == ["function:scripted:"]


@override_settings(AI_MODEL="anthropic:claude-haiku-5-5", AI_PLAN_MODEL="openai:gpt-6.1-sol")
def test_factory_uses_configured_models_outside_test_mode():
    # Deferred model check: no keys are read and nothing is sent.
    assert make_agent("chat").model == "anthropic:claude-haiku-5-5"
    scripted = FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart("x")]))
    assert make_agent("plan", plan=True, test_model=scripted).model == "openai:gpt-6.1-sol"


@override_settings(AI_TEST_DELAY_MS=60)
def test_test_model_honors_the_delay_setting():
    agent = make_agent("slow")
    assert isinstance(agent.model, SlowModel)
    started = time.monotonic()
    agent.run_sync("hello")
    assert time.monotonic() - started >= 0.06


@pytest.mark.django_db(transaction=True)
def test_run_over_the_timeout_fails(home, runner, monkeypatch):
    saved = []

    async def slow(run_work):
        await run_work.run_agent(make_agent("test-plan", plan=True), "Plan")
        # Jump the loop's clock past the run timeout instead of racing a real one, so the agent
        # step always finishes first and the timeout always fires next.
        loop = asyncio.get_running_loop()
        later = loop.time() + settings.AI_RUN_TIMEOUT_SECONDS + 1
        monkeypatch.setattr(loop, "time", lambda: later)
        for _ in range(10):
            await asyncio.sleep(0)
        return Outcome(save=saved.append)

    runner(slow)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    run = refresh(run)
    assert (run.state, run.error) == (RunState.FAILED, TOO_LONG)
    assert run.requests == 1  # Usage up to the timeout is still recorded.
    assert saved == []


@pytest.mark.django_db(transaction=True)
def test_run_over_the_request_limit_fails(home, runner):
    def always_calls_a_tool(messages, info):
        return ModelResponse(parts=[ToolCallPart("lookup", {})])

    async def loops(run_work):
        agent = make_agent("loop", plan=True, test_model=FunctionModel(always_calls_a_tool))

        @agent.tool_plain
        def lookup() -> str:
            return "more"

        await run_work.run_agent(agent, "Plan")
        return Outcome()

    runner(loops)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    run = refresh(run)
    assert (run.state, run.error) == (RunState.FAILED, OVER_LIMIT)
    assert run.requests == 6


@pytest.mark.django_db(transaction=True)
def test_agent_turn_limits_tool_calls(home, runner):
    calls = iter(range(100))

    def calls_tools(messages, info):
        return ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id=f"c{next(calls)}")])

    async def turn(run_work):
        agent = make_agent("turn", test_model=FunctionModel(calls_tools))

        @agent.tool_plain
        def lookup() -> str:
            return "more"

        await run_work.run_agent(agent, "hi")
        return Outcome()

    runner(turn)
    run = start_run(home, RunKind.AGENT_TURN, {"text": "hi"})
    with override_settings(AI_TURN_REQUEST_LIMIT=50, AI_TURN_TOOL_CALLS_LIMIT=3):
        execute_run(run.pk)
    run = refresh(run)
    assert (run.state, run.error) == (RunState.FAILED, TURN_ERRORS[OVER_LIMIT])
    assert run.tool_call_count == 3


@pytest.mark.django_db(transaction=True)
def test_runner_error_fails_the_run_and_saves_nothing(home, runner):
    async def broken(run_work):
        raise RuntimeError("provider down")

    def bad_save(run):
        PlanTemplate.objects.create(household=run.household, days=3, is_draft=True)
        raise ValueError("invalid draft")

    async def saves_badly(run_work):
        return Outcome(save=bad_save)

    runner(broken)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    run_worker()
    assert (refresh(run).state, run.error) == (RunState.FAILED, WENT_WRONG)

    runner(saves_badly)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    run_worker()
    assert (refresh(run).state, run.error) == (RunState.FAILED, WENT_WRONG)
    assert not PlanTemplate.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_unexpected_job_error_ends_the_run(home, monkeypatch):
    from ai.tasks import run_ai_job

    def crash(run_id):
        raise RuntimeError("database went away")

    monkeypatch.setattr("ai.tasks.execute_run", crash)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    with pytest.raises(RuntimeError):
        run_ai_job(run.pk)
    assert (refresh(run).state, run.error) == (RunState.FAILED, WENT_WRONG)
    # procrastinate marks the job failed; then the household can start another run.
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="failed")
    start_run(home, RunKind.NEW_PLAN, REQUEST)


@pytest.mark.django_db(transaction=True)
def test_kind_without_a_runner_fails(home, monkeypatch):
    monkeypatch.setattr(work, "RUNNERS", {})
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    assert refresh(run).state == RunState.FAILED


@pytest.mark.django_db(transaction=True)
def test_stalled_run_is_safe_to_rerun(home, runner):
    runner(plain_agent)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    # A worker took it and was killed mid-run; retry_stalled_jobs requeues the job.
    GenerationRun.objects.filter(pk=run.pk).update(state=RunState.RUNNING, requests=1)
    execute_run(run.pk)
    run = refresh(run)
    assert run.state == RunState.READY
    assert run.requests == 2  # Both attempts count.
    # A finished run is never run again.
    execute_run(run.pk)
    assert refresh(run).requests == 2


# Cancel


@pytest.mark.django_db(transaction=True)
def test_cancel_a_queued_run(home, runner):
    called = []

    async def never(run_work):
        called.append(True)
        return Outcome()

    runner(never)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert cancel_run(run).state == RunState.CANCELLED
    assert ProcrastinateJob.objects.get(pk=run.job_id).status == "cancelled"
    run_worker()
    execute_run(run.pk)  # Even if a worker had taken the job.
    assert called == []
    assert refresh(run).state == RunState.CANCELLED
    # A cancelled run frees the slot and its plan.
    start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert plans_used_this_week(home) == 1


@pytest.mark.django_db(transaction=True)
def test_cancel_is_checked_before_each_model_call(home, runner):
    calls = []

    async def two_steps(run_work):
        agent = make_agent("test-plan", plan=True)
        await run_work.run_agent(agent, "Step one")
        calls.append(1)
        await sync_to_async(cancel_run)(run_work.run)
        await run_work.run_agent(agent, "Step two")
        calls.append(2)
        return Outcome()

    runner(two_steps)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    run = refresh(run)
    assert calls == [1]
    assert run.state == RunState.CANCELLED
    assert run.requests == 1


@pytest.mark.django_db(transaction=True)
def test_a_deleted_run_stops_before_the_next_model_call(home, runner):
    # Deleting the household deletes its runs; a job still running must stop, not keep calling.
    calls = []

    async def two_steps(run_work):
        agent = make_agent("test-plan", plan=True)
        await run_work.run_agent(agent, "Step one")
        calls.append(1)
        await GenerationRun.objects.filter(pk=run_work.run.pk).adelete()
        await run_work.run_agent(agent, "Step two")
        calls.append(2)
        return Outcome()

    runner(two_steps)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    assert calls == [1]
    assert not GenerationRun.objects.filter(pk=run.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_cancel_is_checked_before_saving(home, runner):
    saved = []

    async def cancelled_at_the_end(run_work):
        await sync_to_async(cancel_run)(run_work.run)
        return Outcome(save=saved.append)

    runner(cancelled_at_the_end)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    assert refresh(run).state == RunState.CANCELLED
    assert saved == []


@pytest.mark.django_db
def test_cancel_leaves_a_finished_run_alone(home):
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    end(run, RunState.READY)
    assert cancel_run(run).state == RunState.READY
    assert not refresh(run).cancel_requested


# Ownership rechecks


@pytest.mark.django_db(transaction=True)
def test_owner_is_rechecked_before_saving(home, runner):
    saved = []

    def hand_over():
        new_owner = get_user_model().objects.create_user(username="new", email="new@example.com")
        type(home).objects.filter(pk=home.pk).update(owner=new_owner)

    async def owner_changes(run_work):
        await sync_to_async(hand_over)()
        return Outcome(save=saved.append)

    runner(owner_changes)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST, actor=home.owner)
    execute_run(run.pk)
    assert (refresh(run).state, run.error) == (RunState.FAILED, NOT_OWNER)
    assert saved == []


@pytest.mark.django_db(transaction=True)
def test_inactive_actor_is_refused_when_the_job_starts(home, runner):
    runner(plain_agent)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST, actor=home.owner)
    get_user_model().objects.filter(pk=home.owner_id).update(is_active=False)
    execute_run(run.pk)
    assert (refresh(run).state, run.error) == (RunState.FAILED, NOT_OWNER)
    assert run.requests == 0


@pytest.mark.django_db(transaction=True)
def test_household_deleted_mid_run_writes_nothing(home, runner):
    async def deletes_household(run_work):
        await sync_to_async(type(home).objects.filter(pk=home.pk).delete)()
        return Outcome(save=lambda run: PlanTemplate.objects.create(household=home, days=1))

    runner(deletes_household)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    assert not GenerationRun.objects.exists()
    assert not PlanTemplate.objects.exists()


# Usage and tool-call records


@pytest.mark.django_db
def test_record_usage_adds_to_the_run(home):
    run = start_run(home, RunKind.AGENT_TURN, {"text": "hi"})
    usage = RunUsage(requests=2, tool_calls=3, input_tokens=1000, output_tokens=200)
    usage.cost = Decimal("0.0123456")
    record_usage(run, usage, model_names=["anthropic:claude-haiku-5-5"])
    record_usage(run, RunUsage(requests=1, input_tokens=10), model_names=["test"])
    run = refresh(run)
    assert (run.requests, run.tool_call_count) == (3, 3)
    assert (run.input_tokens, run.output_tokens) == (1010, 200)
    assert run.cost == Decimal("0.012346")
    assert run.model_names == ["anthropic:claude-haiku-5-5", "test"]


@pytest.mark.django_db
def test_log_tool_call_appends_to_the_run(home):
    run = start_run(home, RunKind.AGENT_TURN, {"text": "hi"})
    log_tool_call(
        run, tool="read_plan", arguments={"plan": 1}, result={"ok": True}, caller="Callie"
    )
    log_tool_call(run, tool="add_meal", arguments={}, result={"error": "stale"}, caller="Claude")
    assert [call["tool"] for call in refresh(run).tool_calls] == ["read_plan", "add_meal"]
    assert run.tool_calls[1] == {
        "tool": "add_meal",
        "arguments": {},
        "result": {"error": "stale"},
        "caller": "Claude",
        "summary": "",
        "changed": [],
    }


# Status views


@pytest.fixture
def owner_client(client, home):
    client.force_login(home.owner)
    return client


@pytest.mark.django_db
def test_status_finds_the_run_through_the_household(owner_client, home):
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    response = owner_client.get(reverse("ai:run_status", args=[run.pk]))
    assert response.json() == {
        "id": run.pk,
        "kind": "new_plan",
        "state": "queued",
        "label": "Queued",
        "done": False,
        "error": "",
    }


@pytest.mark.django_db
def test_another_households_run_is_404(owner_client, other):
    theirs = start_run(other, RunKind.NEW_PLAN, REQUEST)
    assert owner_client.get(reverse("ai:run_status", args=[theirs.pk])).status_code == 404
    assert owner_client.post(reverse("ai:run_cancel", args=[theirs.pk])).status_code == 404
    assert refresh(theirs).state == RunState.QUEUED
    # The procrastinate job ID is not a way in either.
    missing = theirs.job_id + 1000
    assert owner_client.get(reverse("ai:run_status", args=[missing])).status_code == 404


@pytest.mark.django_db
def test_cancel_view(owner_client, home):
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert owner_client.get(reverse("ai:run_cancel", args=[run.pk])).status_code == 405
    response = owner_client.post(reverse("ai:run_cancel", args=[run.pk]))
    assert response.json()["state"] == "cancelled"
    assert response.json()["done"] is True


@pytest.mark.django_db
def test_cancel_needs_a_csrf_token(home):
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    client.force_login(home.owner)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert client.post(reverse("ai:run_cancel", args=[run.pk])).status_code == 403
    assert refresh(run).state == RunState.QUEUED


@pytest.mark.django_db
def test_status_needs_login(client, home):
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert client.get(reverse("ai:run_status", args=[run.pk])).status_code == 302
    stranger = make_household("stranger")
    client.force_login(stranger.owner)
    assert client.get(reverse("ai:run_status", args=[run.pk])).status_code == 404
