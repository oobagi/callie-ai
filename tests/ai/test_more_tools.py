"""Callie's library, calendar, shopping, prep, household, and plan-building tools (#31b) on the
sample plan. Nothing reaches a provider: generation runs on the AI_MODEL=test scripted models."""

import pytest
from pydantic_ai import ApprovalRequired
from pydantic_ai.messages import ToolCallPart

from ai import build_tools, household_tools, library_tools, plan_tools
from ai.limits import plans_used_this_week
from ai.manifest import MealPick, PlanManifest
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.tools import CallieDeps
from ai.turns import turn_status
from catalog.models import Equipment, OwnedEquipment
from planning.models import ChangeSource, Meal, MealPlan, PlanChange, PlanTemplate, ShoppingItem
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from tests.helpers import sample_plan

from .test_plan_tools import call, finish, last_returns, refused, scripted, start

TOFU_BOWL, QUESADILLAS, LENTIL_SOUP = 7005, 7007, 7008
JO, MAX, LILY = 7001, 7002, 7003


@pytest.fixture
def sp():
    sp = sample_plan()
    rebuild_prep(sp.plan)
    rebuild_shopping(sp.plan)
    return sp


@pytest.fixture
def deps(sp):
    return CallieDeps(household=sp.household, actor=sp.household.owner)


# Household


@pytest.mark.django_db
def test_household_tools_change_the_household(sp, deps):
    step = call(household_tools.set_portion_size, deps, member_id=MAX, portion_size=2)
    assert step.summary == "Set Max's portion size to 2" and step.changed == ["household"]
    assert sp.household.members.get(pk=MAX).portion_size == 2
    assert refused(household_tools.set_portion_size, deps, member_id=MAX, portion_size=9)[
        "error"
    ] == ("invalid")

    step = call(household_tools.set_cook_days, deps, weekdays=[6, 2])
    assert step.summary == "Set cook days to Wednesday, Sunday"

    step = call(
        household_tools.update_preferences, deps, effort="low", dislikes=["olives", "Olives "]
    )
    assert step.summary == "Updated effort, dislikes"
    sp.household.refresh_from_db()
    assert (sp.household.cook_days, sp.household.effort) == ([2, 6], "low")
    assert sp.household.dislikes == ["olives", "Olives"]
    assert refused(household_tools.update_preferences, deps)["error"] == "invalid"

    oven = Equipment.objects.create(slug="oven", name="Oven")
    step = call(household_tools.set_equipment, deps, add_ids=[oven.pk])
    assert step.summary == "Equipment: added Oven"
    assert OwnedEquipment.objects.filter(household=sp.household, equipment=oven).exists()
    call(household_tools.set_equipment, deps, remove_ids=[oven.pk])
    assert not OwnedEquipment.objects.filter(household=sp.household).exists()
    assert refused(household_tools.set_equipment, deps, add_ids=[999999])["error"] == "not_found"


@pytest.mark.django_db
def test_a_new_allergy_makes_plan_edits_refuse(sp, deps):
    step = call(household_tools.add_exclusion, deps, name="Soy", kind="allergy", member_id=JO)
    assert step.summary == "Added Soy (allergy) for Jo"
    assert sp.household.members.get(pk=JO).allergens[-1] == {"name": "Soy", "custom": True}
    # Jo eats Monday's lunch; swapping in the tofu bowl now breaks Jo's soy allergy.
    error = refused(
        plan_tools.change_meal_recipe,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        meal_id=7003,
        recipe_id=TOFU_BOWL,
    )
    assert error["error"] == "firm_exclusion"
    assert refused(household_tools.add_exclusion, deps, name="soy", kind="allergy", member_id=JO)[
        "error"
    ] == ("invalid")


@pytest.mark.django_db
def test_removing_an_allergy_asks_first(sp, deps):
    with pytest.raises(ApprovalRequired) as asked:
        call(
            household_tools.remove_exclusion,
            deps,
            approved=False,
            name="sesame",
            kind="allergy",
            member_id=LILY,
        )
    assert asked.value.metadata == {"question": "Remove Sesame from Lily's allergies?"}
    step = call(
        household_tools.remove_exclusion, deps, name="sesame", kind="allergy", member_id=LILY
    )
    assert step.summary == "Removed Sesame from Lily"
    assert sp.household.members.get(pk=LILY).allergens == []
    assert refused(
        household_tools.remove_exclusion, deps, name="Sesame", kind="allergy", member_id=LILY
    )["error"] == ("invalid")


@pytest.mark.django_db(transaction=True)
def test_a_confirmed_removal_runs_outside_a_test_transaction(sp, deps):
    # Outside a wrapping transaction the lookup's row lock needs its own atomic block.
    step = call(
        household_tools.remove_exclusion, deps, name="sesame", kind="allergy", member_id=LILY
    )
    assert step.summary == "Removed Sesame from Lily"
    assert sp.household.members.get(pk=LILY).allergens == []


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["", "x" * 81])
def test_a_bad_exclusion_name_is_refused(deps, name):
    error = refused(household_tools.add_exclusion, deps, name=name, kind="allergy", member_id=JO)
    assert error["error"] == "invalid"


# Library and calendar


@pytest.mark.django_db
def test_library_tools(sp, deps):
    template = sp.template.pk
    assert call(
        library_tools.rename_saved_plan, deps, plan_id=template, name="Fall week"
    ).summary == ("Renamed to Fall week")
    copy = call(library_tools.duplicate_saved_plan, deps, plan_id=template)
    assert copy.summary == "Made Fall week copy"
    assert call(library_tools.favorite_saved_plan, deps, plan_id=template).summary == (
        "Favorited Fall week"
    )
    assert PlanTemplate.objects.get(pk=template).is_favorite
    call(library_tools.archive_saved_plan, deps, plan_id=copy.data["plan_id"])
    assert PlanTemplate.objects.get(pk=copy.data["plan_id"]).is_archived

    saved = call(library_tools.save_plan_to_library, deps, plan_id=sp.plan.pk, name="Keeper")
    assert saved.summary == "Saved Keeper to the library"
    assert PlanTemplate.objects.get(pk=saved.data["plan_id"]).meals.count() == 13
    # Names and flags don't touch plan history.
    assert not PlanChange.objects.exists()


@pytest.mark.django_db
def test_placing_over_planned_meals_needs_a_clash_choice(sp, deps):
    error = refused(
        library_tools.place_on_calendar,
        deps,
        start_date="2026-12-13",
        saved_plan_id=sp.template.pk,
    )
    assert error["error"] == "clash" and error["clashes"]
    assert MealPlan.objects.count() == 1

    step = call(
        library_tools.place_on_calendar,
        deps,
        start_date="2026-12-13",
        saved_plan_id=sp.template.pk,
        clash_choice="replace",
    )
    assert step.changed == ["plan", "shopping", "calendar"]
    assert MealPlan.objects.count() == 2
    # The replaced meals left the old plan as undoable calendar-clash changes.
    assert not Meal.objects.filter(plan=sp.plan).exists()
    assert PlanChange.objects.filter(plan=sp.plan, source=ChangeSource.CALENDAR_CLASH).exists()

    one = call(
        library_tools.place_on_calendar,
        deps,
        start_date="2027-01-04",
        recipe_id=LENTIL_SOUP,
        slot="dinner",
    )
    assert one.summary == "Put Red lentil soup on the calendar for Mon Jan 4"
    assert refused(
        library_tools.place_on_calendar, deps, start_date="2027-01-05", recipe_id=LENTIL_SOUP
    )["error"] in {"invalid", "plan_error"}


# Shopping and prep


@pytest.mark.django_db
def test_shopping_tools_work_on_the_household_list(sp, deps):
    shopping = call(
        library_tools.read_shopping_list, deps, start="2026-12-13", end="2026-12-19"
    ).data
    rice = next(line for line in shopping["lines"] if line["name"] == "White rice")
    assert rice["cook_date"] == "2026-12-13" and not rice["checked"]

    call(library_tools.check_shopping_items, deps, item_ids=rice["item_ids"])
    assert ShoppingItem.objects.get(pk=rice["item_ids"][0]).checked
    call(library_tools.set_shopping_amount, deps, item_ids=rice["item_ids"], amount=2000)
    assert ShoppingItem.objects.get(pk=rice["item_ids"][0]).user_amount == 2000
    step = call(library_tools.add_shopping_item, deps, name="Paper towels")
    assert step.summary == "Added Paper towels to the shopping list"
    assert refused(library_tools.add_shopping_item, deps, name=" ")["error"] == "invalid"
    assert refused(library_tools.check_shopping_items, deps, item_ids=[999999])["error"] == (
        "not_found"
    )

    lines = call(library_tools.read_shopping_list, deps, start="2026-12-13", end="2026-12-19")
    names = [line["name"] for line in lines.data["lines"]]
    assert "Paper towels" in names


@pytest.mark.django_db
def test_read_prep(sp, deps):
    prep = call(library_tools.read_prep, deps, plan_id=sp.plan.pk).data
    assert prep["days"][0]["day"] == "2026-12-13"
    assert prep["days"][0]["tasks"] and prep["days"][0]["active_minutes"] > 0


# Build a plan


def manifest(recipe_ids, days=2):
    return PlanManifest(
        name="Built week",
        cook_days=[0],
        meals=[
            MealPick(day=day, slot="dinner", recipe_id=recipe_ids[day % len(recipe_ids)])
            for day in range(days)
        ],
    )


@pytest.mark.django_db
def test_build_plan_returns_a_draft_and_spends_no_plan(sp, deps):
    request = PlanRequest(days=2, meals=["dinner"], eaters=[JO, MAX])
    step = call(
        build_tools.build_plan,
        deps,
        request=request,
        manifest=manifest([LENTIL_SOUP, QUESADILLAS]),
    )
    assert step.summary == "Built a draft: Built week"
    draft = PlanTemplate.objects.get(pk=step.data["draft_plan_id"])
    assert draft.is_draft and draft.meals.count() == 2
    run = GenerationRun.objects.get(draft=draft)
    assert (run.state, run.draft_meta["source"]) == (RunState.READY, "build")
    assert plans_used_this_week(sp.household) == 0

    saved = call(library_tools.save_draft, deps, plan_id=draft.pk)
    assert saved.summary == "Saved Built week to the library"
    assert not PlanTemplate.objects.get(pk=draft.pk).is_draft


@pytest.mark.django_db
def test_build_plan_checks_firm_exclusions(sp, deps):
    request = PlanRequest(days=1, meals=["dinner"], eaters=[LILY])
    error = refused(
        build_tools.build_plan, deps, request=request, manifest=manifest([TOFU_BOWL], 1)
    )
    assert error["error"] == "plan_error"
    assert any("Sesame" in problem or "sesame" in problem for problem in error["problems"])
    assert not GenerationRun.objects.exists()
    assert not PlanTemplate.objects.filter(is_draft=True).exists()


@pytest.mark.django_db
def test_generate_plan_asks_first_and_queues_a_run(sp, deps):
    request = PlanRequest(days=3, meals=["dinner"])
    with pytest.raises(ApprovalRequired) as asked:
        call(build_tools.generate_plan, deps, approved=False, request=request)
    assert asked.value.metadata == {
        "question": "Make a new 3-day plan? It uses 1 of the 5 plans left this week."
    }
    assert not GenerationRun.objects.exists()

    step = call(build_tools.generate_plan, deps, request=request)
    run = GenerationRun.objects.get(pk=step.data["run_id"])
    assert (run.kind, run.state, run.waits_for_slot) == (RunKind.NEW_PLAN, RunState.QUEUED, True)
    assert plans_used_this_week(sp.household) == 1


def test_heavy_work_stays_off_mcp():
    from ai.tools import callie_tools

    metadata = {name: tool.metadata or {} for name, tool in callie_tools.tools.items()}
    assert metadata["generate_plan"] == {"asks_first": True, "heavy_work": True}
    assert metadata["rework_plan"] == {"heavy_work": True}
    assert metadata["build_plan"] == {}


@pytest.mark.django_db(transaction=True)
def test_rework_runs_inside_the_turn_and_returns_a_draft(monkeypatch):
    sp = sample_plan()

    def plan(messages):
        if last_returns(messages):
            return None
        return [
            ToolCallPart(
                "rework_plan",
                {"plan_id": sp.plan.pk, "instructions": "Make it all vegetarian."},
            )
        ]

    scripted(monkeypatch, plan)
    run = finish(start(sp.household, "Make the week vegetarian"))
    assert run.state == RunState.DONE, run.error
    step = run.tool_calls[0]
    assert step["summary"].startswith("Reworked into a draft:")
    draft = PlanTemplate.objects.get(pk=step["result"]["draft_plan_id"])
    assert draft.is_draft
    rework = GenerationRun.objects.get(draft=draft)
    assert (rework.state, rework.draft_meta["source"]) == (RunState.READY, "rework")
    # The planner's requests land on the turn (Callie budget), not as a plan.
    assert run.requests > 2
    assert plans_used_this_week(sp.household) == 0
    # The dated plan itself is unchanged.
    assert MealPlan.objects.get(pk=sp.plan.pk).revision == 1
    assert turn_status(run)["changed"] == ["library"]


@pytest.mark.django_db
@pytest.mark.trial
def test_generate_plan_says_the_free_plan_is_used_when_it_loses_the_race(sp, deps, monkeypatch):
    from ai.limits import trial_plans_limit

    with pytest.raises(ApprovalRequired) as asked:
        call(
            build_tools.generate_plan,
            deps,
            approved=False,
            request=PlanRequest(days=1, meals=["dinner"]),
        )
    question = asked.value.metadata["question"]
    assert question == "Make a new 1-day plan? It uses your free plan."

    def lost(*args, **kwargs):  # Another request took the last plan after the check.
        raise trial_plans_limit()

    monkeypatch.setattr(build_tools, "start_run", lost)
    error = refused(build_tools.generate_plan, deps, request=PlanRequest(days=1, meals=["dinner"]))
    assert error["error"] == "limit"
    assert error["message"] == "You've used your free plan. You can still plan by hand."
