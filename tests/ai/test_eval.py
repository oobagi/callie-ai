"""The provider eval (#32a): fixtures, scoring, and `eval_providers --dry-run`.

Everything runs on the test model, with the real seed library. Nothing reaches a provider.
"""

import json
import re
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart

from accounts.models import Household
from ai import turns, validation
from ai.eval import harness, scenarios
from ai.eval.harness import ERROR, FAIL, PASS, SKIPPED, Provider, Result
from ai.eval.scenarios import PLAN, TURN, Scenario
from ai.models import GenerationRun
from ai.requests import PlanRequest
from catalog.models import Recipe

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

    assert table.startswith("| Provider | Valid plans | Firm exclusions broken | Library reuse")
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
    assert results["library-miss"]["new_ingredients"] > 0
    # The scripted chat model only reads usage, so edits fail and the multi-step ask waits for
    # #31b's shopping tools.
    assert results["turn-single-edit"]["outcome"] == FAIL
    assert results["turn-multi-step"]["outcome"] == SKIPPED
    assert "| test | turn-multi-step | skipped |" in table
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


def test_spending_cap_skips_the_rest(fixtures, monkeypatch):
    def costly(fixtures, scenario, label, repaired):
        return Result(label, scenario.key, scenario.kind, cost=Decimal("0.60"))

    monkeypatch.setattr(harness, "run_one", costly)
    picked = fixtures.pick(["solo-1-day", "solo-7-days", "crowd-1-day"])
    results = harness.run_all(fixtures, picked, [Provider("a", "x:y", "x:y")], max_cost=Decimal(1))
    assert [r.outcome for r in results] == [PASS, PASS, SKIPPED]
    assert results[2].notes == ["Spending cap of $1 reached."]


def test_a_repair_is_counted(seeded, fixtures):
    result = one(fixtures, plan_scenario(fixtures, "repair-test"))
    assert result.outcome == PASS and result.valid and result.repaired

    clean = one(fixtures, plan_scenario(fixtures))
    assert clean.outcome == PASS and not clean.repaired


def test_a_refusal_passes_only_when_no_plan_is_expected(seeded, fixtures):
    refused = one(fixtures, plan_scenario(fixtures, "repair-fail-test", plan=False))
    assert refused.outcome == PASS and refused.repaired
    assert refused.notes[0].startswith("Refused: Callie couldn't fix its plan")

    wanted = one(fixtures, plan_scenario(fixtures, "repair-fail-test"))
    assert wanted.outcome == FAIL and wanted.notes[0].startswith("No plan:")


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


def test_missing_tools_skip_a_turn(fixtures):
    scenario = by_key(fixtures, "turn-multi-step").model_copy(
        update={"needs_tools": ("no_such_tool",)}
    )
    result = one(fixtures, scenario)
    assert result.outcome == SKIPPED
    assert result.notes == ["Needs tools that don't exist yet: no_such_tool."]
