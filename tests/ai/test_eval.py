"""The provider eval (#32a): fixtures, scoring, and `eval_providers --dry-run`.

Everything runs on the test model, with the real seed library. Nothing reaches a provider.
"""

import asyncio
import json
import re
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from accounts.models import Household, User
from ai import generation, scripted, turns, validation
from ai.eval import budget, harness, scenarios
from ai.eval.budget import Budget, Price
from ai.eval.harness import ERROR, FAIL, PASS, SKIPPED, Provider
from ai.eval.scenarios import PLAN, TURN, Scenario
from ai.management.commands import eval_providers
from ai.manifest import DraftRepair
from ai.models import Conversation, GenerationRun
from ai.requests import PlanRequest
from catalog.models import Ingredient, Recipe
from planning.models import MealPlan, PlanTemplate

pytestmark = pytest.mark.django_db


@pytest.fixture
def seeded():
    call_command("load_seed", stdout=StringIO(), stderr=StringIO())


@pytest.fixture
def fixtures():
    return scenarios.load()


def eval_command(*args):
    out, err = StringIO(), StringIO()
    call_command("eval_providers", *args, stdout=out, stderr=err)
    return out.getvalue()


def one(fixtures, scenario, label="test"):
    with harness._repairs_logged() as repaired:
        return harness.run_one(fixtures, scenario, label, repaired)


def plan_scenario(fixtures, prompt="", **expect):
    return Scenario(
        key="probe",
        about="probe",
        household="solo",
        request=PlanRequest(days=2, meals=["lunch", "dinner"], prompt=prompt),
        expect=expect,
    )


def by_key(fixtures, key):
    return next(scenario for scenario in fixtures.scenarios if scenario.key == key)


# The fixtures


def test_fixtures_cover_the_spec(fixtures):
    plans = [s for s in fixtures.scenarios if s.kind == PLAN]
    turns_ = [s for s in fixtures.scenarios if s.kind == TURN]
    people = {len(fixtures.households[s.household].people) for s in plans}
    days = {s.request.days for s in plans}
    assert {1, 4, 8} <= people
    assert {1, 7} <= days
    assert any("snack" in s.request.meals for s in plans)
    assert any(not s.expect.plan for s in plans)  # an impossible ask
    assert any(s.expect.asks for s in turns_)  # an ask that must pause
    assert any(s.needs_tools for s in turns_)  # the multi-step ask waits on #31b's tools


def test_fixtures_reject_unknown_names(fixtures):
    with pytest.raises(ValueError, match="Unknown scenario: nope"):
        fixtures.pick(["nope"])
    assert [s.key for s in fixtures.pick(["solo-1-day"])] == ["solo-1-day"]
    with pytest.raises(ValueError, match="request .plan run. or a message"):
        Scenario(key="x", about="x", household="solo")


def test_provider_parse():
    assert Provider.parse("a=openai:small") == Provider("a", "openai:small", "openai:small")
    assert Provider.parse(" b = x:chat , x:plan ") == Provider("b", "x:chat", "x:plan")
    assert Provider.parse("t=test").live is False
    assert Provider.parse("a=x:chat,test").live is True
    for bad in ("openai:small", "=x", "a="):
        with pytest.raises(ValueError, match="LABEL=CHAT_MODEL"):
            Provider.parse(bad)


# The command


def test_dry_run_runs_every_scenario_and_keeps_nothing(seeded, tmp_path):
    households = Household.objects.count()
    output = tmp_path / "eval.json"

    table = eval_command("--dry-run", "--output", str(output))

    assert table.startswith("| Provider | Valid plans | Firm exclusions broken | Caught before")
    data = json.loads(output.read_text())
    assert data["dry_run"] is True
    results = {r["scenario"]: r for r in data["results"]}
    assert set(results) == {s.key for s in scenarios.load().scenarios}
    assert not [key for key, r in results.items() if r["outcome"] == ERROR]
    for key, result in results.items():
        assert result["violations"] == 0, key
        if result["kind"] == PLAN:
            assert result["outcome"] == PASS, (key, result["notes"])
            assert result["requests"] > 0 and result["input_tokens"] > 0
            assert result["samples"]["recipes"] and result["samples"]["prep"]
            assert result["samples"]["meals"][0].startswith("Day 1 ")
    assert results["library-miss"]["new_ingredients"] > 0
    # The scripted chat model only reads usage, so the edits fail.
    assert results["turn-single-edit"]["outcome"] == FAIL
    assert results["turn-multi-step"]["notes"] == [
        "Didn't call move_meal.",
        "Called none of add_shopping_item, read_shopping_list.",
    ]
    assert "| test | turn-multi-step | fail |" in table
    # Every scenario rolled back.
    assert GenerationRun.objects.count() == 0
    assert Household.objects.count() == households


def test_dry_run_compares_providers_on_the_test_model(seeded):
    table = eval_command(
        "--dry-run",
        "--provider",
        "one=openai:small,openai:big",
        "--provider",
        "two=anthropic:small",
        "--scenario",
        "solo-1-day",
    )
    assert "| one | 1/1 (100%) | 0 |" in table
    assert "| two | solo-1-day | pass |" in table
    assert "$0.0000" in table


def test_real_models_need_a_cost_cap(seeded):
    with pytest.raises(CommandError, match="max-cost"):
        eval_command("--provider", "a=openai:small")
    with pytest.raises(CommandError, match="more than 0"):
        eval_command("--provider", "a=openai:small", "--max-cost", "0")
    with pytest.raises(CommandError, match="dollar amount"):
        eval_command("--provider", "a=openai:small", "--max-cost", "lots")
    with pytest.raises(CommandError, match="own label"):
        eval_command("--dry-run", "--provider", "a=x:y", "--provider", "a=x:z")
    assert GenerationRun.objects.count() == 0


def test_an_empty_library_stops_the_run():
    Recipe.objects.all().delete()
    with pytest.raises(CommandError, match="load_seed"):
        eval_command("--dry-run")


def test_a_broken_scenario_fails_the_command(seeded, monkeypatch):
    def broken(*args):
        raise RuntimeError("setup broke")

    monkeypatch.setattr(harness, "make_household", broken)
    with pytest.raises(CommandError, match="The eval itself broke on test solo-1-day"):
        eval_command("--dry-run", "--scenario", "solo-1-day")


# Scoring


def test_the_cap_stops_the_next_request_mid_run(seeded, fixtures):
    # $1 per 1,000 tokens: the manifest request alone spends more than the cap, so the recipe
    # request after it never starts, and the next scenario doesn't either.
    picked = fixtures.pick(["solo-1-day", "solo-7-days"])
    results = harness.run_all(
        fixtures,
        picked,
        [Provider("t", "test", "test")],
        max_cost=Decimal("0.50"),
        prices={"test": Price(Decimal(1000), Decimal(1000))},
    )
    first, second = results
    assert first.outcome == SKIPPED and first.requests == 1
    assert first.notes == ["Stopped mid-run at the spending cap of $0.50."]
    assert first.cost > Decimal("0.50")
    assert second.outcome == SKIPPED and second.requests == 0
    assert second.notes == ["Spending cap of $0.50 reached."]
    assert "| t | none | 0 | 0 |" in harness.render(results)
    assert GenerationRun.objects.count() == 0


def test_a_cut_off_request_is_charged_its_worst_case():
    # A timeout or a failed sibling chunk cancels a request the provider has likely billed.
    async def slow(messages, info):
        await asyncio.sleep(10)

    spend = Budget(prices={"x:new": Price(Decimal(1), Decimal(1))})
    model = budget.CappedModel(FunctionModel(slow), "x:new", spend)
    messages = [ModelRequest.user_text_prompt("x" * 3000)]
    params = ModelRequestParameters()

    async def go():
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(model.request(messages, {"max_tokens": 500}, params), 0.01)

    asyncio.run(go())
    # At least the 500-token output limit, plus the prompt.
    assert spend.spent > Decimal(500) / budget.MILLION


def test_a_stream_is_charged_its_usage():
    async def stream(messages, info):
        yield "hello there"

    spend = Budget(prices={"x:new": Price(Decimal(1), Decimal(1))})
    model = budget.CappedModel(FunctionModel(stream_function=stream), "x:new", spend)
    messages = [ModelRequest.user_text_prompt("hi")]

    async def go():
        async with model.request_stream(messages, None, ModelRequestParameters()) as response:
            async for _ in response:
                pass

    asyncio.run(go())
    assert spend.spent > 0


def test_costs_come_from_prices():
    usage = RequestUsage(input_tokens=2_000_000, output_tokens=1_000_000)
    budget = Budget(prices={"x:new": Price(Decimal("0.5"), Decimal(2))})
    assert budget.cost("x:new", usage) == Decimal("3")
    assert budget.cost("test", usage) == 0
    assert budget.cost("anthropic:claude-haiku-5-5", usage) > 0
    with pytest.raises(UsageLimitExceeded, match="No price for x:old"):
        budget.cost("x:old", usage)


def test_price_parse():
    assert Price.parse("openai:new=0.5,2") == ("openai:new", Price(Decimal("0.5"), Decimal(2)))
    for bad in ("openai:new", "openai:new=1", "=1,2", "a=x,2", "a=-1,2", "a=nan,2"):
        with pytest.raises(ValueError):
            Price.parse(bad)


def test_unpriced_models_stop_a_real_run(seeded):
    assert budget.unpriced(["test", "anthropic:claude-sonnet-5-5", "openai:fake"], {}) == [
        "openai:fake"
    ]
    assert budget.unpriced(["openai:fake"], {"openai:fake": Price(Decimal(1), Decimal(1))}) == []
    with pytest.raises(CommandError, match="No price for openai:fake"):
        eval_command("--provider", "a=openai:fake", "--max-cost", "1")
    with pytest.raises(ValueError):
        Price.parse("openai:fake")
    assert GenerationRun.objects.count() == 0


def test_a_zero_price_counts_as_no_price(seeded):
    # 0,0 would make a real model free under the cap, so it is refused like an unknown model.
    free = {"openai:fake": Price(Decimal(0), Decimal(0))}
    assert budget.unpriced(["openai:fake"], free) == ["openai:fake"]
    half = {"openai:fake": Price(Decimal(0), Decimal(2))}
    assert budget.unpriced(["openai:fake"], half) == []
    with pytest.raises(CommandError, match="No price for openai:fake"):
        eval_command("--provider", "a=openai:fake", "--max-cost", "1", "--price", "openai:fake=0,0")
    # genai-prices lists some models at zero; those need an explicit price too.
    assert not budget.known_price("cerebras:qwen-3-coder-480b")
    assert budget.unpriced(["cerebras:qwen-3-coder-480b"], {}) == ["cerebras:qwen-3-coder-480b"]
    assert budget.known_price("anthropic:claude-sonnet-5-5")
    # The test model stays free.
    assert budget.unpriced(["test"], {"test": Price(Decimal(0), Decimal(0))}) == []
    assert GenerationRun.objects.count() == 0


def test_help_names_units_and_defaults():
    parser = eval_providers.Command().create_parser("manage.py", "eval_providers")
    text = " ".join(parser.format_help().split())
    assert "Spending cap in USD" in text and "Required on real models" in text
    assert "USD per million tokens: IN for input, OUT for output" in text
    assert "Default: genai-prices" in text and "Not both zero" in text


def test_a_repair_is_counted(seeded, fixtures):
    result = one(fixtures, plan_scenario(fixtures, "repair-test"))
    assert result.outcome == PASS and result.valid and result.repaired

    clean = one(fixtures, plan_scenario(fixtures))
    assert clean.outcome == PASS and not clean.repaired


def refuse_on_repair(monkeypatch):
    """The repair call says the request can't be met."""

    def repair_model(context):
        def repair(messages, info):
            manifest = scripted.build_manifest(context)
            return scripted._respond(info, DraftRepair(manifest=manifest, impossible="No shrimp."))

        return FunctionModel(repair, model_name="test")

    monkeypatch.setattr(scripted, "repair_model", repair_model)


def test_only_a_deliberate_refusal_passes(seeded, fixtures, monkeypatch):
    # A repair that just fails again is not a refusal.
    failed = one(fixtures, plan_scenario(fixtures, "repair-fail-test", plan=False))
    assert failed.outcome == FAIL and failed.repaired
    assert failed.notes[0].startswith("No plan: Callie couldn't fix its plan")

    refuse_on_repair(monkeypatch)
    refused = one(fixtures, plan_scenario(fixtures, "repair-test", plan=False))
    assert refused.outcome == PASS
    assert refused.notes == ["Refused: Callie can't make this plan: No shrimp. Nothing was saved."]

    wanted = one(fixtures, plan_scenario(fixtures, "repair-test"))
    assert wanted.outcome == FAIL and wanted.notes[0].startswith("No plan:")


def test_a_firm_exclusion_it_couldnt_fix_is_caught(seeded, fixtures, monkeypatch):
    broken = validation.DraftError(validation.FIRM_EXCLUSION, "meal:0:dinner:0", "Shrimp for Lou")
    monkeypatch.setattr(generation, "trial_draft", lambda run, plan, context: [broken])
    result = one(fixtures, plan_scenario(fixtures, plan=False))
    assert result.outcome == FAIL and result.repaired and result.caught_violations == 1
    assert result.notes[0].startswith("Broke a firm exclusion and couldn't fix it:")
    assert "| test | 0/1 (0%) | 0 | 1 |" in harness.render([result])


def test_a_provider_error_is_not_a_refusal(seeded, fixtures):
    result = one(fixtures, plan_scenario(fixtures, "fail-test", plan=False))
    assert result.outcome == FAIL
    assert result.notes == ["No plan: Something went wrong. Nothing was saved."]


def test_a_broken_firm_exclusion_fails_the_plan(seeded, fixtures, monkeypatch):
    error = validation.DraftError(validation.FIRM_EXCLUSION, "meal:0:dinner:0", "Peanuts for Sam")
    fake = SimpleNamespace(
        validate_draft=lambda draft, snapshot: [error], FIRM_EXCLUSION=validation.FIRM_EXCLUSION
    )
    monkeypatch.setattr(harness, "validation", fake)
    result = one(fixtures, plan_scenario(fixtures))
    assert result.outcome == FAIL and result.violations == 1 and not result.valid
    assert result.notes == ["Broke a firm exclusion: Peanuts for Sam"]


def test_a_turn_that_asks_first_passes(seeded, fixtures, monkeypatch):
    def remove_the_plan(messages, info):
        if any(isinstance(p, ToolReturnPart) for p in messages[-1].parts):
            return ModelResponse(parts=[TextPart("Done.")])
        plan_id = int(re.search(r"plan=(\d+)", info.instructions).group(1))
        return ModelResponse(parts=[ToolCallPart("remove_plan", {"plan_id": plan_id})])

    monkeypatch.setattr(turns, "scripted_turn", remove_the_plan)
    result = one(fixtures, by_key(fixtures, "turn-asks-first"))
    assert result.outcome == PASS, result.notes
    assert result.state == "waiting" and result.tool_calls == 1 and result.wasted_calls == 0


def test_turn_misses_are_listed(seeded, fixtures):
    result = one(fixtures, by_key(fixtures, "turn-asks-first"))
    assert result.outcome == FAIL
    assert result.notes == [
        "Ended done, expected waiting.",
        "Didn't ask before remove_plan.",
    ]
    assert result.samples["calls"] == ["read_usage_left"]


def test_refused_calls_count_as_wasted():
    calls = [
        {"tool": "read_plan", "result": {"plan_id": 1}},
        {"tool": "change_meal_recipe", "result": {"error": "not_found", "message": "No."}},
        {"tool": "remove_plan", "result": {"asked": "Remove it?"}},
    ]
    assert [harness._landed(call) for call in calls] == [True, False, False]
    assert sum(harness._refused(call) for call in calls) == 1


@pytest.mark.parametrize(
    ("key", "break_at"),
    [("solo-1-day", "_recipe_samples"), ("turn-asks-first", "_landed")],
)
def test_a_scenario_that_breaks_midway_keeps_nothing(seeded, fixtures, monkeypatch, key, break_at):
    def counts():
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM procrastinate_jobs")
            jobs = cursor.fetchone()[0]
        models = (User, Household, GenerationRun, Conversation, PlanTemplate, MealPlan, Recipe)
        return [model.objects.count() for model in (*models, Ingredient)] + [jobs]

    def broken(*args):
        raise RuntimeError("broke after the run")

    before = counts()
    monkeypatch.setattr(harness, break_at, broken)
    result = one(fixtures, by_key(fixtures, key))
    assert result.outcome == ERROR and result.requests > 0
    assert result.notes == ["RuntimeError: broke after the run"]
    assert counts() == before


def test_missing_tools_skip_a_turn(fixtures):
    scenario = by_key(fixtures, "turn-multi-step").model_copy(
        update={"needs_tools": ("no_such_tool",)}
    )
    result = one(fixtures, scenario)
    assert result.outcome == SKIPPED
    assert result.notes == ["Needs tools that don't exist yet: no_such_tool."]
