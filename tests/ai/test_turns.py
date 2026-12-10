"""Callie chat turns (#64): steps, confirmations, limits, page context, history, and the
household-scoped chat views. Models are the AI_MODEL=test scripted model or a FunctionModel;
nothing reaches a provider."""

import datetime
from decimal import Decimal

import pytest
from asgiref.sync import async_to_sync
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from procrastinate.contrib.django.models import ProcrastinateJob
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from ai import turns
from ai.context import clean_context
from ai.limits import (
    ONE_JOB,
    WEEKLY_BUDGET,
    LimitReached,
    callie_budget_left,
    model_settings,
    usage_limits,
    week_start,
)
from ai.models import ACTIVE_STATES, Conversation, GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import cancel_run, start_run
from ai.tools import CallieDeps, Step, StepToolset, ask, asks_first, owned
from ai.turns import (
    DENIED,
    WINDOW_TURNS,
    TurnNotWaiting,
    confirm_turn,
    conversation_for,
    start_turn,
    trim,
    turn_status,
)
from ai.work import execute_run
from catalog.models import ProvenanceSource, Recipe, RecipeKind
from planning.models import MealPlan, PlanTemplate

from .conftest import make_household
from .test_runs import run_worker


def refresh(run):
    run.refresh_from_db()
    return run


def turn(household, text="What's left this week?", context=None):
    return start_turn(conversation_for(household), text, context)


def finish(run):
    """Run the turn's job, as the worker would."""
    execute_run(run.pk)
    run = refresh(run)
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")
    return run


def make_plan(household, start=datetime.date(2026, 12, 14)):
    return MealPlan.objects.create(household=household, name="Week", start_date=start, days=3)


@pytest.fixture
def remove_tool(monkeypatch):
    """A Callie tool set with an asks-first "remove a dated plan" tool, like #31's, and a model
    that calls it for the plan ID in the message."""
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()

    @asks_first(toolset)
    async def remove_dated_plan(ctx: RunContext[CallieDeps], plan_id: int) -> Step:
        plan = await owned(ctx, MealPlan, pk=plan_id)
        ask(ctx, f"Remove {plan.name}? Its shopping checks and prep progress go with it.")
        await plan.adelete()
        return Step(summary=f"Removed {plan.name}", changed=["plan"])

    def model(messages, info):
        last = messages[-1].parts[-1]
        if isinstance(last, ToolReturnPart):
            if last.outcome == "retried":  # The tool refused the ID.
                return ModelResponse(parts=[TextPart("I can't find that plan.")])
            return ModelResponse(parts=[TextPart(f"Result: {last.content}")])
        plan_id = int(last.content.split()[-1])
        return ModelResponse(parts=[ToolCallPart("remove_dated_plan", {"plan_id": plan_id})])

    monkeypatch.setattr(turns, "turn_toolsets", lambda test_mode: [StepToolset(toolset)])
    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))


# A scripted turn with AI_MODEL=test


@pytest.mark.django_db(transaction=True)
def test_scripted_turn_records_a_step_and_a_reply(home):
    run = turn(home)
    assert (run.kind, run.state, run.actor) == (RunKind.AGENT_TURN, RunState.QUEUED, home.owner)
    assert run.conversation == home.conversation

    run = finish(run)

    assert run.state == RunState.DONE
    assert run.reply == "Done."
    status = turn_status(run)
    assert status["steps"] == ["Checked this week's usage"]
    assert status["changes"] == []
    assert run.tool_calls[0]["tool"] == "read_usage_left"
    assert run.tool_calls[0]["caller"] == "Callie"
    assert run.tool_calls[0]["result"] == {"plans_left": 5, "chat_budget_left_percent": 100}
    # Tokens, cost, and latency are recorded on every turn.
    assert run.requests == 2 and run.tool_call_count == 1
    assert run.input_tokens > 0 and run.output_tokens > 0
    assert run.cost == Decimal(0)
    assert run.latency_ms is not None and run.finished_at is not None
    history = ModelMessagesTypeAdapter.validate_python(Conversation.objects.get().messages)
    assert len(history) == 4  # Message, tool call, tool result, reply.


@pytest.mark.django_db(transaction=True)
def test_the_next_turn_sees_the_conversation(home, monkeypatch):
    seen = []

    def model(messages, info):
        seen.append(
            [part.content for m in messages for part in m.parts if hasattr(part, "content")]
        )
        return ModelResponse(parts=[TextPart("Hi")])

    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))
    finish(turn(home, "first"))
    finish(turn(home, "second"))
    assert seen[1] == ["first", "Hi", "second"]


@pytest.mark.django_db(transaction=True)
def test_confirm_test_pauses_then_resumes_on_confirm(home):
    run = finish(turn(home, "please confirm-test"))

    assert run.state == RunState.WAITING
    assert run.finished_at is None and not run.is_final
    status = turn_status(run)
    assert status["waiting"] is True
    assert status["confirmation"] == {
        "questions": ["Run the confirm test step?"],
        "password": False,
        "settings_url": "",
    }
    assert status["steps"] == [] and run.reply == ""
    first_leg = run.latency_ms
    assert not home.ai_runs.filter(state__in=ACTIVE_STATES).exists()  # Waiting frees the slot.

    run = confirm_turn(run, approve=True)
    assert run.state == RunState.QUEUED
    run = finish(run)

    assert run.state == RunState.DONE
    assert run.reply == "Done."
    assert turn_status(run)["steps"] == ["Ran the confirm test step"]
    assert run.pending_confirmation is None
    assert run.requests == 2
    assert run.latency_ms >= first_leg


@pytest.mark.django_db(transaction=True)
def test_the_worker_runs_a_turn_through_its_confirmation(home):
    run = turn(home, "confirm-test")
    run_worker()
    assert refresh(run).state == RunState.WAITING
    confirm_turn(run, approve=True)
    run_worker()
    run = refresh(run)
    assert (run.state, run.reply) == (RunState.DONE, "Done.")
    assert ProcrastinateJob.objects.get(pk=run.job_id).status == "succeeded"


@pytest.mark.django_db(transaction=True)
def test_cancel_on_a_confirmation_resumes_and_skips_the_step(home):
    run = finish(turn(home, "confirm-test"))
    run = finish(confirm_turn(run, approve=False))

    assert run.state == RunState.DONE
    assert run.reply == "Okay, I left it as it is."
    assert turn_status(run)["steps"] == []
    assert [call["result"] for call in run.tool_calls] == [
        {"asked": "Run the confirm test step?"},
        {"denied": True},
    ]


# Asks-first tools (acceptance scenario 5)


@pytest.mark.django_db(transaction=True)
def test_removing_a_dated_plan_asks_first(home, remove_tool):
    plan = make_plan(home)
    run = finish(turn(home, f"Remove plan {plan.pk}"))

    assert run.state == RunState.WAITING
    assert MealPlan.objects.filter(pk=plan.pk).exists()
    assert turn_status(run)["confirmation"]["questions"] == [
        "Remove Week? Its shopping checks and prep progress go with it."
    ]

    run = finish(confirm_turn(run, approve=True))

    assert run.state == RunState.DONE
    assert not MealPlan.objects.filter(pk=plan.pk).exists()
    status = turn_status(run)
    assert status["changes"] == ["Removed Week"]
    assert status["changed"] == ["plan"]


@pytest.mark.django_db(transaction=True)
def test_a_declined_removal_leaves_the_plan(home, remove_tool):
    plan = make_plan(home)
    run = finish(turn(home, f"Remove plan {plan.pk}"))
    run = finish(confirm_turn(run, approve=False))
    assert run.state == RunState.DONE
    assert run.reply == f"Result: {DENIED}"
    assert MealPlan.objects.filter(pk=plan.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_tools_only_reach_the_households_own_rows(home, other, remove_tool):
    theirs = make_plan(other)
    run = finish(turn(home, f"Remove plan {theirs.pk}"))
    # Refused before any ask: the model gets a retry, the other plan is untouched.
    assert run.state == RunState.DONE
    assert run.reply == "I can't find that plan."
    assert run.pending_confirmation is None
    assert run.tool_calls[0]["result"] == {
        "error": "not_found",
        "message": "Nothing with that ID in this household.",
    }
    assert MealPlan.objects.filter(pk=theirs.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_an_approved_call_is_checked_again_when_it_runs(home, remove_tool):
    plan = make_plan(home)
    run = finish(turn(home, f"Remove plan {plan.pk}"))
    # The plan moves to another household before the yes (a stand-in for any change).
    MealPlan.objects.filter(pk=plan.pk).update(household=make_household("third"))
    run = finish(confirm_turn(run, approve=True))
    assert run.reply == "I can't find that plan."
    assert MealPlan.objects.filter(pk=plan.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_an_asks_first_tool_that_never_asks_fails_and_writes_nothing(home, monkeypatch):
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()

    @asks_first(toolset)
    async def forgets_to_ask(ctx: RunContext[CallieDeps]) -> Step:
        await PlanTemplate.objects.acreate(household=ctx.deps.household, name="Oops", days=1)
        return Step(summary="Did it anyway", changed=["plan"])

    def model(messages, info):
        return ModelResponse(parts=[ToolCallPart("forgets_to_ask", {})])

    monkeypatch.setattr(turns, "turn_toolsets", lambda test_mode: [StepToolset(toolset)])
    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))
    run = finish(turn(home, "go"))
    assert (run.state, run.error) == (RunState.FAILED, "Something went wrong.")
    assert not PlanTemplate.objects.exists()
    assert turn_status(run)["changes"] == []


@pytest.mark.django_db(transaction=True)
def test_writes_before_an_ask_are_rolled_back(home, monkeypatch):
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()

    @asks_first(toolset)
    async def writes_then_asks(ctx: RunContext[CallieDeps]) -> Step:
        await PlanTemplate.objects.acreate(household=ctx.deps.household, name="Early", days=1)
        ask(ctx, "Go?")
        return Step(summary="Went", changed=["plan"])

    def model(messages, info):
        return ModelResponse(parts=[ToolCallPart("writes_then_asks", {})])

    monkeypatch.setattr(turns, "turn_toolsets", lambda test_mode: [StepToolset(toolset)])
    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))
    run = finish(turn(home, "go"))
    assert run.state == RunState.WAITING
    assert not PlanTemplate.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_confirm_after_the_budget_is_spent_ends_the_turn(home, settings):
    settings.AI_WEEKLY_BUDGET_USD = "0.50"
    waiting = finish(turn(home, "confirm-test"))
    GenerationRun.objects.filter(pk=waiting.pk).update(cost=Decimal("0.50"))

    run = confirm_turn(waiting, approve=True)

    assert (run.state, run.error) == (
        RunState.FAILED,
        "You've used this week's Callie budget. It resets on Monday.",
    )
    assert run.finished_at is not None
    assert refresh(run).requests == 1  # Only the first leg's request.
    assert not ProcrastinateJob.objects.filter(status="todo").exists()  # Nothing queued.
    with pytest.raises(TurnNotWaiting):
        confirm_turn(run, approve=True)


@pytest.mark.django_db(transaction=True)
def test_turn_limits_hold_across_confirmations(home, settings, monkeypatch):
    settings.AI_TURN_REQUEST_LIMIT = 3
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()

    @asks_first(toolset)
    async def again(ctx: RunContext[CallieDeps]) -> Step:
        ask(ctx, "Again?")
        return Step(summary="Did it")

    counter = iter(range(100))

    def model(messages, info):
        return ModelResponse(parts=[ToolCallPart("again", {}, tool_call_id=f"a{next(counter)}")])

    monkeypatch.setattr(turns, "turn_toolsets", lambda test_mode: [StepToolset(toolset)])
    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))
    run = finish(turn(home, "go"))
    for _ in range(5):
        if run.state != RunState.WAITING:
            break
        run = finish(confirm_turn(run, approve=True))
    assert (run.state, run.error) == (
        RunState.FAILED,
        "Callie hit this turn's usage limit and stopped.",
    )
    assert run.requests == 3


def test_turn_limits_cap_tokens_and_subtract_earlier_legs(settings):
    settings.AI_TURN_REQUEST_LIMIT = 8
    settings.AI_TURN_TOOL_CALLS_LIMIT = 12
    settings.AI_TURN_TOKEN_LIMIT = 40000
    settings.AI_TURN_MAX_OUTPUT_TOKENS = 1000
    fresh = usage_limits(RunKind.AGENT_TURN)
    assert (fresh.request_limit, fresh.tool_calls_limit, fresh.total_tokens_limit) == (8, 12, 40000)
    assert model_settings(RunKind.AGENT_TURN) == {"max_tokens": 1000}
    used = GenerationRun(requests=3, tool_call_count=5, input_tokens=9000, output_tokens=1000)
    left = usage_limits(RunKind.AGENT_TURN, used=used)
    assert (left.request_limit, left.tool_calls_limit, left.total_tokens_limit) == (5, 7, 30000)
    spent = GenerationRun(requests=20, tool_call_count=20, input_tokens=50000)
    over = usage_limits(RunKind.AGENT_TURN, used=spent)
    assert (over.request_limit, over.tool_calls_limit, over.total_tokens_limit) == (0, 0, 0)


@pytest.mark.django_db(transaction=True)
def test_a_stalled_turn_with_a_landed_write_is_not_rerun(home, writer, monkeypatch):
    run = turn(home, "Save two plans")
    # A worker took the turn, a write landed, then the worker died.
    log = {"tool": "save_plan", "arguments": {}, "result": {}, "caller": "Callie"}
    GenerationRun.objects.filter(pk=run.pk).update(
        state=RunState.RUNNING,
        tool_calls=[{**log, "summary": "Saved First", "changed": ["plan"]}],
    )
    monkeypatch.setattr(turns, "scripted_model", lambda: pytest.fail("the model ran again"))

    run = finish(run)

    assert (run.state, run.error) == (RunState.FAILED, "Something went wrong.")
    assert turn_status(run)["changes"] == ["Saved First"]
    assert not PlanTemplate.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_stalled_turn_without_writes_starts_over(home):
    run = turn(home)
    GenerationRun.objects.filter(pk=run.pk).update(state=RunState.RUNNING)
    assert finish(run).state == RunState.DONE


@pytest.mark.django_db(transaction=True)
def test_confirm_only_answers_a_waiting_turn(home):
    done = finish(turn(home))
    with pytest.raises(TurnNotWaiting):
        confirm_turn(done, approve=True)

    waiting = finish(turn(home, "confirm-test"))
    confirm_turn(waiting, approve=True)
    with pytest.raises(TurnNotWaiting):
        confirm_turn(waiting, approve=True)  # Already answered.
    finish(waiting)

    queued = turn(home, "confirm-test")
    with pytest.raises(TurnNotWaiting):
        confirm_turn(queued, approve=True)


@pytest.mark.django_db(transaction=True)
def test_confirm_waits_for_the_households_slot(home):
    waiting = finish(turn(home, "confirm-test"))
    start_run(home, RunKind.NEW_PLAN, PlanRequest(days=1, meals=["dinner"]))
    with pytest.raises(LimitReached) as refused:
        confirm_turn(waiting, approve=True)
    assert refused.value.limit == ONE_JOB
    assert refresh(waiting).state == RunState.WAITING


@pytest.mark.django_db(transaction=True)
def test_a_new_message_drops_an_unanswered_ask(home):
    waiting = finish(turn(home, "confirm-test"))
    turn(home, "never mind")
    assert refresh(waiting).state == RunState.CANCELLED


@pytest.mark.django_db(transaction=True)
def test_cancel_ends_a_waiting_turn(home):
    waiting = finish(turn(home, "confirm-test"))
    assert cancel_run(waiting).state == RunState.CANCELLED
    with pytest.raises(TurnNotWaiting):
        confirm_turn(waiting, approve=True)


# Failed and cancelled turns keep the writes that landed


@pytest.fixture
def writer(monkeypatch):
    """A tool that saves a plan per call; `after` decides what the model does next."""
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()
    state = {"after": None}

    @toolset.tool
    async def save_plan(ctx: RunContext[CallieDeps], name: str) -> Step:
        await PlanTemplate.objects.acreate(household=ctx.deps.household, name=name, days=1)
        if state["after"] == "cancel":
            await GenerationRun.objects.filter(pk=ctx.deps.work.run.pk).aupdate(
                cancel_requested=True
            )
        return Step(summary=f"Saved {name}", changed=["plan"])

    def model(messages, info):
        if isinstance(messages[-1].parts[-1], ToolReturnPart):
            if state["after"] == "fail":
                raise RuntimeError("provider down")
            return ModelResponse(parts=[ToolCallPart("save_plan", {"name": "Second"})])
        return ModelResponse(parts=[ToolCallPart("save_plan", {"name": "First"})])

    monkeypatch.setattr(turns, "turn_toolsets", lambda test_mode: [StepToolset(toolset)])
    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))
    return state


@pytest.mark.django_db(transaction=True)
def test_a_failed_turn_keeps_and_lists_the_writes_that_landed(home, writer):
    writer["after"] = "fail"
    run = finish(turn(home, "Save two plans"))
    assert (run.state, run.error) == (RunState.FAILED, "Something went wrong.")
    assert list(PlanTemplate.objects.values_list("name", flat=True)) == ["First"]
    assert turn_status(run)["changes"] == ["Saved First"]
    assert run.reply == ""
    assert run.requests == 1  # Usage is recorded on a failed turn too.


@pytest.mark.django_db(transaction=True)
def test_a_cancelled_turn_stops_before_the_next_tool_call(home, writer):
    writer["after"] = "cancel"
    run = finish(turn(home, "Save two plans"))
    assert run.state == RunState.CANCELLED
    assert list(PlanTemplate.objects.values_list("name", flat=True)) == ["First"]
    assert turn_status(run)["changes"] == ["Saved First"]


# Limits


@pytest.mark.django_db
def test_over_the_weekly_budget_the_turn_is_refused(home, settings):
    settings.AI_WEEKLY_BUDGET_USD = "0.50"
    waiting = turn(home, "confirm-test")
    GenerationRun.objects.filter(pk=waiting.pk).update(
        state=RunState.WAITING,
        pending_confirmation={"calls": [], "messages": []},
        cost=Decimal("0.50"),
    )
    assert callie_budget_left(home) == 0

    with pytest.raises(LimitReached) as refused:
        turn(home, "one more")
    assert refused.value.limit == WEEKLY_BUDGET
    assert refused.value.message == "You've used this week's Callie budget. It resets on Monday."
    assert GenerationRun.objects.count() == 1
    assert refresh(waiting).state == RunState.WAITING  # A refused message drops nothing.


@pytest.mark.django_db
def test_budget_counts_only_this_weeks_turns(home, settings):
    settings.AI_WEEKLY_BUDGET_USD = "2.00"
    this_week = week_start(home)
    rows = [
        (RunKind.AGENT_TURN, this_week, "0.30"),
        (RunKind.AGENT_TURN, this_week - datetime.timedelta(days=7), "1.00"),
        (RunKind.NEW_PLAN, this_week, "1.00"),  # Plans have their own limit.
    ]
    for kind, week, cost in rows:
        GenerationRun.objects.create(
            household=home, kind=kind, week_start=week, cost=Decimal(cost), state=RunState.DONE
        )
    assert callie_budget_left(home) == Decimal("1.70")
    GenerationRun.objects.create(
        household=home,
        kind=RunKind.AGENT_TURN,
        week_start=this_week,
        cost=Decimal("5"),
        state=RunState.DONE,
    )
    assert callie_budget_left(home) == 0


@pytest.mark.django_db
def test_one_ai_job_per_household(home, other):
    start_run(home, RunKind.NEW_PLAN, PlanRequest(days=1, meals=["dinner"]))
    with pytest.raises(LimitReached) as refused:
        turn(home)
    assert refused.value.limit == ONE_JOB
    assert turn(other).state == RunState.QUEUED


@pytest.mark.django_db
def test_message_must_have_text(home):
    with pytest.raises(ValidationError):
        turn(home, "   ")
    with pytest.raises(ValidationError):
        turn(home, "x" * 2001)
    assert not GenerationRun.objects.exists()


@pytest.mark.django_db
def test_a_chat_only_starts_turns_for_its_household(home, other):
    with pytest.raises(PermissionDenied):
        start_run(home, RunKind.AGENT_TURN, {"text": "hi"}, conversation=conversation_for(other))
    with pytest.raises(PermissionDenied):
        start_run(
            home,
            RunKind.NEW_PLAN,
            PlanRequest(days=1, meals=["dinner"]),
            conversation=conversation_for(home),
        )


# Page context


def make_recipe(owner, slug):
    return Recipe.objects.create(
        owner=owner,
        slug=slug,
        kind=RecipeKind.values[0],
        provenance_source=ProvenanceSource.values[0],
    )


@pytest.mark.django_db
def test_page_context_drops_other_households_and_unknown_ids(home, other):
    mine, theirs = make_plan(home), make_plan(other)
    my_recipe, their_recipe = make_recipe(home, "mine"), make_recipe(other, "theirs")
    shared = make_recipe(None, "shared")
    their_template = PlanTemplate.objects.create(household=other, days=1)
    raw = {
        "page": "plan",
        "date": "2026-12-15",
        "plan": mine.pk,
        "saved_plan": their_template.pk,
        "recipe": my_recipe.pk,
        "meal": 999999,
        "household": other.pk,
    }
    assert clean_context(home, raw) == {
        "page": "plan",
        "date": "2026-12-15",
        "plan": mine.pk,
        "recipe": my_recipe.pk,
    }
    assert clean_context(home, {"plan": theirs.pk, "recipe": their_recipe.pk}) == {}
    assert clean_context(home, {"recipe": shared.pk}) == {"recipe": shared.pk}
    bad = {"page": "<script>", "date": "soon", "plan": "1; drop", "recipe": True}
    assert clean_context(home, bad) == {}
    assert clean_context(home, ["plan", 1]) == {}


@pytest.mark.django_db(transaction=True)
def test_the_model_sees_only_checked_context(home, other, monkeypatch):
    mine, theirs = make_plan(home), make_plan(other)
    instructions = []

    def model(messages, info):
        instructions.append(info.instructions)
        return ModelResponse(parts=[TextPart("ok")])

    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))
    run = turn(home, "Make this lighter", {"page": "plan", "plan": theirs.pk, "meal": mine.pk})
    assert run.request["context"] == {"page": "plan"}
    finish(run)
    assert f"plan={theirs.pk}" not in instructions[0]
    assert "The user is looking at: page=plan." in instructions[0]

    run = finish(turn(home, "Make this lighter", {"page": "plan", "plan": mine.pk}))
    assert f"plan={mine.pk}" in instructions[1]


# History window


def _exchange(n):
    return [
        ModelRequest(parts=[UserPromptPart(f"message {n}")]),
        ModelResponse(parts=[ToolCallPart("read_usage_left", {}, tool_call_id=f"c{n}")]),
        ModelRequest(parts=[ToolReturnPart("read_usage_left", "ok", tool_call_id=f"c{n}")]),
        ModelResponse(parts=[TextPart(f"reply {n}")]),
    ]


def test_trim_keeps_whole_turns():
    messages = [m for n in range(WINDOW_TURNS + 3) for m in _exchange(n)]
    kept = trim(messages)
    assert len(kept) == WINDOW_TURNS * 4
    assert kept[0].parts[0].content == "message 3"
    assert trim(messages[:8]) == messages[:8]


@pytest.mark.django_db(transaction=True)
def test_the_stored_conversation_is_trimmed(home):
    conversation = conversation_for(home)
    old = [m for n in range(WINDOW_TURNS + 5) for m in _exchange(n)]
    conversation.messages = ModelMessagesTypeAdapter.dump_python(old, mode="json")
    conversation.save()
    finish(turn(home))
    stored = ModelMessagesTypeAdapter.validate_python(refresh(conversation).messages)
    prompts = [
        part.content
        for message in stored
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    assert len(prompts) == WINDOW_TURNS
    assert prompts[-1] == "What's left this week?"


# Tool helpers


@pytest.mark.django_db
def test_owned_refuses_another_households_id(home, other):
    theirs = make_plan(other)

    class Ctx:
        deps = CallieDeps(household=home)

    with pytest.raises(ModelRetry):
        async_to_sync(owned)(Ctx, MealPlan, pk=theirs.pk)


# Chat views


@pytest.fixture
def owner_client(client, home):
    client.force_login(home.owner)
    return client


@pytest.mark.django_db
def test_start_and_read_a_turn(owner_client, home):
    plan = make_plan(home)
    response = owner_client.post(
        reverse("ai:turn_start"),
        {"text": "Hi", "context": {"page": "plan", "plan": plan.pk}},
        content_type="application/json",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "queued"
    assert body["context"] == {"page": "plan", "plan": plan.pk}
    detail = owner_client.get(reverse("ai:turn_detail", args=[body["id"]])).json()
    assert detail == body
    turns_list = owner_client.get(reverse("ai:chat")).json()["turns"]
    assert [t["id"] for t in turns_list] == [body["id"]]


@pytest.mark.django_db
def test_start_turn_view_reports_limits_and_bad_input(owner_client, home):
    form = owner_client.post(reverse("ai:turn_start"), {"text": "Hi", "context": "not json"})
    assert form.status_code == 201
    busy = owner_client.post(reverse("ai:turn_start"), {"text": "Again"})
    assert busy.status_code == 429
    assert busy.json()["limit"] == ONE_JOB
    empty = owner_client.post(reverse("ai:turn_start"), {"text": ""})
    assert empty.status_code == 400


@pytest.mark.django_db
def test_confirm_view_takes_only_a_yes_or_no(owner_client, home):
    run = turn(home, "confirm-test")
    assert owner_client.post(reverse("ai:turn_confirm", args=[run.pk])).status_code == 409
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")
    pending = {
        "calls": [{"id": "c1", "tool": "confirm_test", "arguments": {}, "question": "Go?"}],
        "messages": [],
    }
    GenerationRun.objects.filter(pk=run.pk).update(
        state=RunState.WAITING, pending_confirmation=pending
    )
    response = owner_client.post(
        reverse("ai:turn_confirm", args=[run.pk]),
        {"approve": True, "calls": [{"id": "forged", "tool": "delete_account"}]},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["state"] == "queued"
    assert refresh(run).pending_confirmation == {**pending, "approved": True}


@pytest.mark.django_db
def test_another_households_turn_is_404(owner_client, home, other):
    theirs = turn(other, "confirm-test")
    GenerationRun.objects.filter(pk=theirs.pk).update(
        state=RunState.WAITING, pending_confirmation={"calls": [], "messages": []}
    )
    assert owner_client.get(reverse("ai:turn_detail", args=[theirs.pk])).status_code == 404
    confirm = owner_client.post(reverse("ai:turn_confirm", args=[theirs.pk]), {"approve": "yes"})
    assert confirm.status_code == 404
    assert refresh(theirs).state == RunState.WAITING
    # A plan run isn't a turn, even in the household.
    plan_run = start_run(home, RunKind.NEW_PLAN, PlanRequest(days=1, meals=["dinner"]))
    assert owner_client.get(reverse("ai:turn_detail", args=[plan_run.pk])).status_code == 404


@pytest.mark.django_db
def test_chat_views_need_login(client, home):
    run = turn(home)
    assert client.get(reverse("ai:turn_detail", args=[run.pk])).status_code == 302
    assert client.post(reverse("ai:turn_start"), {"text": "hi"}).status_code == 302
    assert client.get(reverse("ai:chat")).status_code == 302
