"""Callie's read and plan-edit tools and turn Undo (#31a) on the sample plan.

Tools are called directly with a tool context, as MCP does, and through whole turns on a
scripted FunctionModel. Nothing reaches a provider."""

import datetime
import json

import pytest
from asgiref.sync import async_to_sync
from django.core.exceptions import ObjectDoesNotExist
from django.urls import reverse
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from ai import plan_tools, turns
from ai.models import RunState
from ai.tools import TOOL_RETRIES, CallieDeps, Refusal, callie_tools, chat_tools
from ai.turns import confirm_turn, conversation_for, start_turn, turn_status, undo_turn
from catalog.models import RecipeVersion
from planning.models import (
    ChangeSource,
    Meal,
    MealPlan,
    PlanChange,
    PlanState,
    PrepTask,
    ShoppingItem,
)
from planning.services.edits import (
    Actor,
    AddMeal,
    ChangeServings,
    EditError,
    NothingToUndo,
    apply_edit,
)
from tests.helpers import SAMPLE_SUNDAY, sample_plan

from .conftest import make_household
from .test_turns import finish

DAY = datetime.timedelta(days=1)
TOFU, CHICKEN, BLACK_BEANS, OLIVE_OIL, TAHINI = 7010, 7002, 7013, 7005, 7030
LILY = 7003
TOFU_BOWL, QUESADILLAS, LENTIL_SOUP = 7005, 7007, 7008


def call(tool, deps, approved=True, **args):
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage(), tool_call_approved=approved)
    return async_to_sync(tool)(ctx, **args)


def refused(tool, deps, **args) -> dict:
    with pytest.raises(Refusal) as caught:
        call(tool, deps, **args)
    assert json.loads(caught.value.message) == caught.value.error
    return caught.value.error


@pytest.fixture
def sp():
    return sample_plan()


@pytest.fixture
def deps(sp):
    return CallieDeps(household=sp.household, actor=sp.household.owner)


def meal(pk):
    return Meal.objects.select_related("recipe_version").get(pk=pk)


# Reads


@pytest.mark.django_db
def test_read_tools_return_bounded_household_data(sp, deps):
    household = call(plan_tools.read_household, deps).data
    assert [m["name"] for m in household["members"]] == ["Jo", "Max", "Lily"]
    assert household["members"][2]["allergens"] == [{"name": "Sesame", "custom": False}]

    plans = call(plan_tools.list_plans, deps).data
    assert [p["plan_id"] for p in plans["dated_plans"]] == [sp.plan.pk]
    assert [p["plan_id"] for p in plans["saved_plans"]] == [sp.template.pk]

    plan = call(plan_tools.read_plan, deps, plan_id=sp.plan.pk).data
    assert plan["revision"] == 1 and plan["cook_days"] == ["2026-12-13", "2026-12-18"]
    first = plan["meals"][0]
    assert first == {
        "meal_id": 7001,
        "day": "2026-12-13",
        "slot": "dinner",
        "recipe_id": 7004,
        "title": "Chicken and vegetable rice bowl",
        "eater_ids": [7001, 7002, 7003],
        "servings": None,
    }
    saved = call(plan_tools.read_plan, deps, plan_id=sp.template.pk, saved=True).data
    assert saved["saved"] is True and saved["meals"][0]["day"] == 0

    found = call(plan_tools.search_recipes, deps, query="lentil").data["recipes"]
    assert [r["recipe_id"] for r in found] == [LENTIL_SOUP]
    recipe = call(plan_tools.read_recipe, deps, recipe_id=TOFU_BOWL).data
    assert recipe["ingredients"][0]["ingredient_id"] == TOFU
    assert {c["title"] for c in recipe["components"]} >= {"Sesame ginger sauce"}
    tofu = call(plan_tools.search_ingredients, deps, query="tofu").data["ingredients"]
    assert tofu == [
        {"ingredient_id": TOFU, "name": "Firm tofu", "unit": "g", "exclusion_tags": ["soy"]}
    ]
    rules = call(plan_tools.list_storage_rules, deps).data["storage_rules"]
    assert "sample-leftovers" in {rule["slug"] for rule in rules}


@pytest.mark.django_db
def test_reads_never_reach_another_household(sp):
    other = make_household("other")
    deps = CallieDeps(household=other, actor=other.owner)
    assert refused(plan_tools.read_plan, deps, plan_id=sp.plan.pk)["error"] == "not_found"
    assert call(plan_tools.list_plans, deps).data == {"dated_plans": [], "saved_plans": []}


# Plan edits


@pytest.mark.django_db
def test_an_edit_applies_now_and_records_one_change(sp, deps):
    step = call(
        plan_tools.change_meal_recipe,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        meal_id=7006,
        recipe_id=LENTIL_SOUP,
    )
    assert (
        step.summary == "Changed Tue Dec 15 dinner from Roasted vegetable pasta to Red lentil soup"
    )
    assert step.changed == ["plan", "shopping"]
    assert step.data == {"plan_id": sp.plan.pk, "saved": False, "revision": 2}
    assert meal(7006).recipe_version.recipe_id == LENTIL_SOUP
    change = PlanChange.objects.get()
    assert (change.source, change.actor, change.run) == (
        ChangeSource.CALLIE,
        sp.household.owner,
        None,
    )


@pytest.mark.django_db
def test_every_manual_edit_is_a_tool(sp, deps):
    plan = sp.plan.pk

    def edit(tool, **args):
        revision = MealPlan.objects.get(pk=plan).revision
        return call(tool, deps, plan_id=plan, revision=revision, **args).summary

    assert edit(plan_tools.change_meal_servings, meal_id=7006, servings=5) == (
        "Set Tue Dec 15 dinner to 5 servings"
    )
    assert edit(plan_tools.change_meal_eaters, meal_id=7006, eater_ids=[7001]).startswith(
        "Changed who eats Tue Dec 15 dinner: Jo"
    )
    assert edit(plan_tools.move_meal, meal_id=7006, day="2026-12-16", slot="lunch") == (
        "Moved Roasted vegetable pasta from Tue Dec 15 dinner to Wed Dec 16 lunch"
    )
    assert edit(
        plan_tools.add_meal, recipe_id=QUESADILLAS, day="2026-12-19", slot="lunch", eater_ids=[7001]
    ) == ("Added Black bean quesadillas to Sat Dec 19 lunch")
    assert edit(plan_tools.delete_meal, meal_id=7004) == (
        "Deleted Hummus and carrot sticks from Mon Dec 14 snack"
    )
    assert edit(plan_tools.add_cook_day, day="2026-12-16") == "Added a cook day on Wed Dec 16"
    assert PlanChange.objects.count() == 6
    assert MealPlan.objects.get(pk=plan).revision == 7

    # A saved plan uses day numbers.
    step = call(
        plan_tools.add_cook_day, deps, plan_id=sp.template.pk, revision=1, day="2", saved=True
    )
    assert step.summary == "Added a cook day on Day 3" and step.changed == ["plan"]


@pytest.mark.django_db
def test_bad_calls_return_machine_readable_errors(sp, deps):
    stale = refused(plan_tools.delete_meal, deps, plan_id=sp.plan.pk, revision=0, meal_id=7004)
    assert stale["error"] == "stale_revision" and stale["current_revision"] == 1

    theirs = make_household("other")
    their_plan = MealPlan.objects.create(
        household=theirs, name="Theirs", start_date=SAMPLE_SUNDAY, days=3
    )
    for args in (
        {"plan_id": their_plan.pk, "meal_id": 7004},  # another household's plan
        {"plan_id": sp.plan.pk, "meal_id": 999999},  # unknown meal
    ):
        error = refused(plan_tools.delete_meal, deps, revision=1, **args)
        assert error == {"error": "not_found", "message": "Nothing with that ID in this household."}

    bad_day = refused(
        plan_tools.move_meal,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        meal_id=7004,
        day="2027-01-30",
        slot="lunch",
    )
    assert bad_day == {"error": "invalid", "message": "Pick a day inside the plan."}
    no_servings = refused(
        plan_tools.add_meal,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        recipe_id=LENTIL_SOUP,
        day="2026-12-19",
        slot="lunch",
        eater_ids=[],
    )
    assert no_servings["error"] == "plan_error" and no_servings["problems"]
    assert not PlanChange.objects.exists()
    assert MealPlan.objects.get(pk=sp.plan.pk).revision == 1


@pytest.mark.django_db
def test_an_edit_that_breaks_a_firm_exclusion_is_refused(sp, deps):
    # Lily is allergic to sesame; the tofu bowl's sauce has sesame oil.
    for tool, args in (
        (plan_tools.change_meal_eaters, {"meal_id": 7002, "eater_ids": [7001, 7002, LILY]}),
        (plan_tools.change_meal_recipe, {"meal_id": 7003, "recipe_id": TOFU_BOWL}),
        (
            plan_tools.add_meal,
            {"recipe_id": TOFU_BOWL, "day": "2026-12-19", "slot": "lunch", "eater_ids": [LILY]},
        ),
    ):
        error = refused(tool, deps, plan_id=sp.plan.pk, revision=1, **args)
        assert error["error"] == "firm_exclusion"
        assert "sesame, which Lily can't have" in error["problems"][0]
    assert not PlanChange.objects.exists()
    assert sorted(e.pk for e in meal(7002).eaters.all()) == [7001, 7002]

    # Without Lily the same recipe is fine.
    call(
        plan_tools.change_meal_eaters,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        meal_id=7002,
        eater_ids=[7001],
    )


@pytest.mark.django_db
def test_substitute_an_ingredient_makes_a_private_version(sp, deps):
    step = call(
        plan_tools.substitute_ingredient,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        meal_id=7002,
        replace_ingredient_id=TOFU,
        with_ingredient_id=CHICKEN,
    )
    assert step.summary == "Used Chicken thigh instead of Firm tofu in Mon Dec 14 lunch"
    assert step.changed == ["plan", "shopping", "recipes"]
    version = meal(7002).recipe_version
    assert version.household == sp.household and version.sealed
    assert version.recipe_id == TOFU_BOWL and version.title == "Sesame tofu rice bowl"
    assert [line.ingredient_id for line in version.ingredients.all()] == [CHICKEN]
    assert version.ingredients.get().amount == 400
    assert version.components.count() == 3
    # The shared version is untouched.
    assert RecipeVersion.objects.get(pk=7005).ingredients.get().ingredient_id == TOFU
    assert PlanChange.objects.count() == 1

    # Different units need an amount; nothing is saved without one.
    error = refused(
        plan_tools.substitute_ingredient,
        deps,
        plan_id=sp.plan.pk,
        revision=2,
        meal_id=7001,
        replace_ingredient_id=CHICKEN,
        with_ingredient_id=OLIVE_OIL,
    )
    assert error["error"] == "invalid"
    missing = refused(
        plan_tools.substitute_ingredient,
        deps,
        plan_id=sp.plan.pk,
        revision=2,
        meal_id=7001,
        replace_ingredient_id=TOFU,
        with_ingredient_id=BLACK_BEANS,
    )
    assert missing["error"] == "invalid" and "component" in missing["message"]
    assert RecipeVersion.objects.filter(household=sp.household).count() == 1


@pytest.mark.django_db
def test_create_a_recipe_then_plan_it(sp, deps):
    step = call(
        plan_tools.create_recipe,
        deps,
        title="Bean and rice bowl",
        servings=4,
        storage_rule="sample-leftovers",
        ingredients=[
            plan_tools.IngredientAmount(ingredient_id=BLACK_BEANS, amount=400),
            plan_tools.IngredientAmount(ingredient_id=7001, amount=300),
        ],
        steps=["Cook the rice.", "Warm the beans and serve."],
    )
    assert step.summary == "Wrote a new recipe: Bean and rice bowl"
    recipe_id = step.data["recipe_id"]
    call(
        plan_tools.add_meal,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        recipe_id=recipe_id,
        day="2026-12-19",
        slot="lunch",
        eater_ids=[7001, LILY],
    )
    assert (
        MealPlan.objects.get(pk=sp.plan.pk)
        .meals.filter(recipe_version__recipe_id=recipe_id)
        .exists()
    )

    error = refused(
        plan_tools.create_recipe,
        deps,
        title="Nope",
        servings=2,
        storage_rule="not-a-rule",
        ingredients=[plan_tools.IngredientAmount(ingredient_id=7001, amount=1)],
        steps=["Cook."],
    )
    assert error["error"] == "invalid"


@pytest.mark.django_db
def test_undo_plan_change_is_the_plan_page_undo(sp, deps):
    call(plan_tools.delete_meal, deps, plan_id=sp.plan.pk, revision=1, meal_id=7004)
    step = call(plan_tools.undo_plan_change, deps, plan_id=sp.plan.pk, revision=2)
    assert step.summary == "Undid: Deleted Hummus and carrot sticks from Mon Dec 14 snack"
    assert Meal.objects.filter(pk=7004).exists()
    nothing = refused(plan_tools.undo_plan_change, deps, plan_id=sp.plan.pk, revision=3)
    assert nothing == {"error": "nothing_to_undo", "message": "Nothing to undo."}


@pytest.mark.django_db
def test_a_connected_agents_edits_name_the_agent(sp):
    deps = CallieDeps(household=sp.household, actor=sp.household.owner, agent="Claude")
    call(plan_tools.delete_meal, deps, plan_id=sp.plan.pk, revision=1, meal_id=7004)
    change = PlanChange.objects.get()
    assert (change.source, change.agent) == (ChangeSource.CONNECTED_AGENT, "Claude")


def test_mcp_sees_the_shared_tools_and_not_turn_undo():
    names = set(callie_tools.tools)
    assert {"read_plan", "change_meal_recipe", "substitute_ingredient", "remove_plan"} <= names
    assert "undo_turn" not in names and set(chat_tools.tools) == {"undo_turn"}
    kinds = {name: tool.metadata or {} for name, tool in callie_tools.tools.items()}
    assert kinds["read_plan"] == {"read_only": True}
    assert kinds["remove_plan"] == {"asks_first": True}
    assert kinds["change_meal_recipe"] == {}


# Whole turns


def scripted(monkeypatch, plan):
    """A model that runs the tool calls `plan(messages)` returns, then replies."""

    def model(messages, info):
        parts = plan(messages)
        return ModelResponse(parts=parts or [TextPart("Done.")])

    monkeypatch.setattr(turns, "scripted_model", lambda: FunctionModel(model))


def last_returns(messages):
    return [p for p in messages[-1].parts if isinstance(p, ToolReturnPart)]


def retry_contents(messages):
    """The refusals the model saw, parsed from their JSON."""
    return [
        json.loads(p.content)
        for m in messages
        for p in m.parts
        if isinstance(p, ToolReturnPart) and p.outcome == "retried"
    ]


def start(household, text):
    return start_turn(conversation_for(household), text)


@pytest.mark.django_db(transaction=True)
def test_a_stale_revision_comes_back_and_the_model_retries(monkeypatch):
    sp = sample_plan()
    calls = []

    def plan(messages):
        calls.append(len(calls))
        if len(calls) == 1:
            return [
                ToolCallPart("delete_meal", {"plan_id": sp.plan.pk, "revision": 9, "meal_id": 7004})
            ]
        errors = retry_contents(messages)
        if len(calls) == 2:
            assert errors[-1]["error"] == "stale_revision"
            revision = errors[-1]["current_revision"]
            return [
                ToolCallPart(
                    "delete_meal", {"plan_id": sp.plan.pk, "revision": revision, "meal_id": 7004}
                )
            ]
        return None

    scripted(monkeypatch, plan)
    run = finish(start(sp.household, "Drop Monday's snack"))

    assert run.state == RunState.DONE and run.reply == "Done."
    assert not Meal.objects.filter(pk=7004).exists()
    logged = [(c["tool"], c["result"].get("error")) for c in run.tool_calls]
    assert logged == [("delete_meal", "stale_revision"), ("delete_meal", None)]
    assert all(c["caller"] == "Callie" for c in run.tool_calls)
    status = turn_status(run)
    assert status["changes"] == ["Deleted Hummus and carrot sticks from Mon Dec 14 snack"]
    assert status["changed"] == ["plan", "shopping"] and status["can_undo"] is True
    assert PlanChange.objects.get().run == run


@pytest.mark.django_db(transaction=True)
def test_removing_a_dated_plan_asks_first(monkeypatch):
    sp = sample_plan()

    def plan(messages):
        if last_returns(messages):
            return None
        return [ToolCallPart("remove_plan", {"plan_id": sp.plan.pk})]

    scripted(monkeypatch, plan)
    run = finish(start(sp.household, "Remove this week"))
    assert run.state == RunState.WAITING
    assert turn_status(run)["confirmation"]["questions"] == [
        "Remove Sample week (Sun Dec 13 to Sat Dec 19) from the calendar? Its shopping checks "
        "and prep progress go with it."
    ]
    assert MealPlan.objects.get(pk=sp.plan.pk).state == PlanState.UPCOMING

    run = finish(confirm_turn(run, approve=True))
    assert run.state == RunState.DONE
    assert MealPlan.objects.get(pk=sp.plan.pk).state == PlanState.REMOVED
    assert turn_status(run)["changes"] == ["Removed Sample week from the calendar"]


def two_edits(sp):
    def plan(messages):
        if last_returns(messages):
            return None
        return [
            ToolCallPart("delete_meal", {"plan_id": sp.plan.pk, "revision": 1, "meal_id": 7004}),
            ToolCallPart(
                "change_meal_servings",
                {
                    "plan_id": sp.template.pk,
                    "revision": 1,
                    "meal_id": 7001,
                    "servings": 3,
                    "saved": True,
                },
            ),
        ]

    return plan


@pytest.mark.django_db(transaction=True)
def test_undo_reverts_every_plan_change_of_a_turn(monkeypatch, client):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Drop the snack and set servings"))
    assert PlanChange.objects.filter(run=run).count() == 2

    client.force_login(sp.household.owner)
    response = client.post(reverse("ai:turn_undo", args=[run.pk]))
    assert response.status_code == 200
    body = response.json()
    assert body["can_undo"] is False
    assert len(body["undone"]) == 2
    assert Meal.objects.filter(pk=7004).exists()
    assert sp.template.meals.get(pk=7001).servings_override is None
    assert not PlanChange.objects.exists()

    again = client.post(reverse("ai:turn_undo", args=[run.pk]))
    assert again.status_code == 409 and again.json() == {"error": "Nothing to undo."}


@pytest.mark.django_db(transaction=True)
def test_turn_undo_refuses_when_the_plan_changed_since(monkeypatch):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Two edits"))
    owner = sp.household.owner
    plan = MealPlan.objects.get(pk=sp.plan.pk)
    apply_edit(plan, ChangeServings(7006, 2), plan.revision, Actor(owner, ChangeSource.MANUAL))

    with pytest.raises(EditError, match="changed after that reply"):
        undo_turn(run, owner)
    assert PlanChange.objects.filter(run=run).count() == 2  # Nothing was undone.

    other = make_household("other")
    with pytest.raises(ObjectDoesNotExist):
        undo_turn(run, other.owner)


@pytest.mark.django_db(transaction=True)
def test_undo_that_calls_the_undo_tool_for_the_last_reply(monkeypatch):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    first = finish(start(sp.household, "Two edits"))

    def plan(messages):
        if last_returns(messages):
            return None
        return [ToolCallPart("undo_turn", {})]

    scripted(monkeypatch, plan)
    second = finish(start(sp.household, "undo that"))
    assert turn_status(second)["changes"] == ["Undid 2 changes"]
    assert turn_status(first)["can_undo"] is False
    assert Meal.objects.filter(pk=7004).exists()

    third = finish(start(sp.household, "undo that"))
    assert third.tool_calls[0]["result"]["error"] == "nothing_to_undo"
    with pytest.raises(NothingToUndo):
        undo_turn(first, sp.household.owner)


# Over MCP (#65b)


@pytest.mark.django_db
def test_the_real_tools_work_over_mcp(client, settings, sp):
    from django.core.cache import cache

    from .test_mcp import RESOURCE, give_token, tool_list
    from .test_mcp import call as mcp_call

    settings.MCP_RESOURCE_URL = RESOURCE
    settings.SITE_URL = "http://localhost:8000"
    cache.clear()
    token = give_token(sp.household.owner, name="Claude")
    tools = tool_list(client, token)
    assert "undo_turn" not in tools
    assert tools["read_plan"]["annotations"]["readOnlyHint"] is True
    assert tools["remove_plan"]["annotations"]["destructiveHint"] is True

    plan = mcp_call(client, token, "read_plan", {"plan_id": sp.plan.pk})
    assert plan["structuredContent"]["data"]["revision"] == 1

    stale = mcp_call(
        client, token, "delete_meal", {"plan_id": sp.plan.pk, "revision": 0, "meal_id": 7004}
    )
    assert stale["isError"] is True
    assert json.loads(stale["content"][0]["text"])["error"] == "stale_revision"

    done = mcp_call(
        client, token, "delete_meal", {"plan_id": sp.plan.pk, "revision": 1, "meal_id": 7004}
    )
    assert done["structuredContent"]["changed"] == ["plan", "shopping"]
    change = PlanChange.objects.get()
    assert (change.source, change.agent) == (ChangeSource.CONNECTED_AGENT, "Claude")
    cache.clear()


# Review follow-ups


@pytest.mark.django_db
def test_a_second_offending_meal_in_the_same_slot_is_refused(sp, deps):
    """A meal made by hand already breaks Lily's sesame allergy at Sat lunch. Adding the same
    recipe to the same slot for Lily has the same warning text, but it's a new problem."""
    owner = sp.household.owner
    plan = MealPlan.objects.get(pk=sp.plan.pk)
    apply_edit(
        plan,
        AddMeal(RecipeVersion.objects.get(pk=7005), datetime.date(2026, 12, 19), "lunch", (LILY,)),
        1,
        Actor(owner, ChangeSource.MANUAL),
    )
    error = refused(
        plan_tools.add_meal,
        deps,
        plan_id=sp.plan.pk,
        revision=2,
        recipe_id=TOFU_BOWL,
        day="2026-12-19",
        slot="lunch",
        eater_ids=[LILY],
    )
    assert error["error"] == "firm_exclusion"
    assert PlanChange.objects.count() == 1


@pytest.mark.django_db
def test_an_ingredient_swap_that_breaks_an_allergy_leaves_nothing(sp, deps):
    # Lily eats Monday's quesadillas; tahini has sesame.
    error = refused(
        plan_tools.substitute_ingredient,
        deps,
        plan_id=sp.plan.pk,
        revision=1,
        meal_id=7003,
        replace_ingredient_id=BLACK_BEANS,
        with_ingredient_id=TAHINI,
    )
    assert error["error"] == "firm_exclusion"
    assert meal(7003).recipe_version_id == 7007
    assert not RecipeVersion.objects.filter(household=sp.household).exists()
    assert not PlanChange.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_the_retry_cap_stops_a_model_that_keeps_failing(monkeypatch):
    sp = sample_plan()

    def plan(messages):
        return [
            ToolCallPart("delete_meal", {"plan_id": sp.plan.pk, "revision": 99, "meal_id": 7004})
        ]

    scripted(monkeypatch, plan)
    run = finish(start(sp.household, "Keep trying"))
    assert run.state == RunState.FAILED
    assert [call["result"]["error"] for call in run.tool_calls] == ["stale_revision"] * (
        TOOL_RETRIES + 1
    )
    assert Meal.objects.filter(pk=7004).exists()


@pytest.mark.django_db(transaction=True)
def test_a_second_undo_finds_nothing_and_keeps_older_history(monkeypatch, client):
    sp = sample_plan()
    owner = sp.household.owner
    plan = MealPlan.objects.get(pk=sp.plan.pk)
    # History from before the turn, which a second Undo must never touch.
    apply_edit(plan, ChangeServings(7006, 2), 1, Actor(owner, ChangeSource.MANUAL))
    MealPlan.objects.filter(pk=sp.plan.pk).update(revision=1)  # The turn reads revision 1.
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Two edits"))
    assert PlanChange.objects.filter(run=run).count() == 2

    assert len(undo_turn(run, owner)) == 2
    with pytest.raises(NothingToUndo):
        undo_turn(run, owner)
    assert PlanChange.objects.filter(plan=sp.plan, source=ChangeSource.MANUAL).count() == 1

    client.force_login(owner)
    assert client.post(reverse("ai:turn_undo", args=[run.pk])).status_code == 409


@pytest.mark.django_db(transaction=True)
def test_another_households_undo_is_a_404(monkeypatch, client):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Two edits"))
    client.force_login(make_household("other").owner)
    assert client.post(reverse("ai:turn_undo", args=[run.pk])).status_code == 404
    assert PlanChange.objects.filter(run=run).count() == 2


@pytest.mark.django_db(transaction=True)
def test_a_turn_that_removed_a_plan_offers_no_undo(monkeypatch):
    sp = sample_plan()

    def plan(messages):
        if last_returns(messages):
            return None
        return [ToolCallPart("remove_plan", {"plan_id": sp.plan.pk})]

    scripted(monkeypatch, plan)
    run = finish(confirm_turn(finish(start(sp.household, "Remove it")), approve=True))
    assert PlanChange.objects.filter(run=run).exists()
    assert turn_status(run)["can_undo"] is False


@pytest.mark.django_db(transaction=True)
def test_an_undo_that_would_break_the_plan_is_a_409(monkeypatch, client):
    from planning.services.batches import PlanValidationError

    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Two edits"))

    def broken(*args, **kwargs):
        raise PlanValidationError([])

    monkeypatch.setattr(turns, "undo", broken)
    client.force_login(sp.household.owner)
    response = client.post(reverse("ai:turn_undo", args=[run.pk]))
    assert response.status_code == 409
    assert "Use Undo on the plan" in response.json()["error"]


# Placements (#201)


def place_week(sp, choice="replace", start="2026-12-13"):
    def plan(messages):
        if last_returns(messages):
            return None
        args = {"start_date": start, "saved_plan_id": sp.template.pk, "clash_choice": choice}
        return [ToolCallPart("place_on_calendar", args)]

    return plan


def slot_meals(household, date, slot="dinner"):
    meals = Meal.objects.filter(plan__household=household, date=date, slot=slot)
    return sorted(meals.exclude(plan__state=PlanState.REMOVED).values_list("pk", flat=True))


@pytest.mark.django_db(transaction=True)
def test_replace_then_undo_leaves_only_the_original_meals(monkeypatch):
    sp = sample_plan()
    sunday = datetime.date(2026, 12, 13)
    before = slot_meals(sp.household, sunday)
    scripted(monkeypatch, place_week(sp))
    run = finish(start(sp.household, "Put my saved week on this week, replace what's there"))
    placed = MealPlan.objects.exclude(pk=sp.plan.pk).get()
    assert turn_status(run)["can_undo"] is True

    undone = undo_turn(run, sp.household.owner)
    assert slot_meals(sp.household, sunday) == before
    assert undone[0] == "Removed Sample week from the calendar"
    placed.refresh_from_db()
    assert placed.state == PlanState.REMOVED
    removed = placed.changes.get()
    assert (removed.source, removed.run_id) == (ChangeSource.MANUAL, None)
    assert turn_status(run)["can_undo"] is False
    with pytest.raises(NothingToUndo):
        undo_turn(run, sp.household.owner)


@pytest.mark.django_db(transaction=True)
def test_a_turn_that_only_placed_a_plan_can_be_undone(monkeypatch):
    sp = sample_plan()
    scripted(monkeypatch, place_week(sp, choice=None, start="2027-01-03"))
    run = finish(start(sp.household, "Put my saved week on Jan 3"))
    placed = MealPlan.objects.exclude(pk=sp.plan.pk).get()
    assert not PlanChange.objects.filter(run=run).exists()
    assert turn_status(run)["can_undo"] is True

    assert undo_turn(run, sp.household.owner) == ["Removed Sample week from the calendar"]
    placed.refresh_from_db()
    assert placed.state == PlanState.REMOVED
    assert MealPlan.objects.get(pk=sp.plan.pk).state != PlanState.REMOVED


@pytest.mark.django_db(transaction=True)
def test_undo_keeps_a_placed_plan_the_user_edited_since(monkeypatch):
    sp = sample_plan()
    scripted(monkeypatch, place_week(sp, choice=None, start="2027-01-03"))
    run = finish(start(sp.household, "Put my saved week on Jan 3"))
    placed = MealPlan.objects.exclude(pk=sp.plan.pk).get()
    meal = placed.meals.first()
    owner = sp.household.owner
    apply_edit(
        placed, ChangeServings(meal.pk, 2), placed.revision, Actor(owner, ChangeSource.MANUAL)
    )

    assert turn_status(run)["can_undo"] is False
    with pytest.raises(EditError, match="changed after that reply"):
        undo_turn(run, owner)
    placed.refresh_from_db()
    assert placed.state != PlanState.REMOVED


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("started", ["shopping", "prep"])
def test_undo_keeps_a_placed_plan_with_shopping_or_prep_started(monkeypatch, started):
    sp = sample_plan()
    scripted(monkeypatch, place_week(sp, choice=None, start="2027-01-03"))
    run = finish(start(sp.household, "Put my saved week on Jan 3"))
    placed = MealPlan.objects.exclude(pk=sp.plan.pk).get()
    if started == "shopping":
        rows = ShoppingItem.objects.filter(plan=placed)
    else:
        rows = PrepTask.objects.filter(batch__plan=placed)
    assert rows.exists()
    rows.filter(pk=rows.first().pk).update(checked=True)

    assert turn_status(run)["can_undo"] is False
    with pytest.raises(EditError, match="You've started shopping or prep for Sample week"):
        undo_turn(run, sp.household.owner)
    placed.refresh_from_db()
    assert placed.state != PlanState.REMOVED
    assert rows.filter(checked=True).exists()


@pytest.mark.django_db(transaction=True)
def test_undo_that_reaches_a_turn_that_only_placed(monkeypatch):
    sp = sample_plan()
    scripted(monkeypatch, place_week(sp, choice=None, start="2027-01-03"))
    first = finish(start(sp.household, "Put my saved week on Jan 3"))

    def plan(messages):
        if last_returns(messages):
            return None
        return [ToolCallPart("undo_turn", {})]

    scripted(monkeypatch, plan)
    second = finish(start(sp.household, "undo that"))
    assert turn_status(second)["changes"] == ["Undid 1 change"]
    first.refresh_from_db()
    assert turn_status(first)["can_undo"] is False
    assert turn_status(first)["undone"] is True
