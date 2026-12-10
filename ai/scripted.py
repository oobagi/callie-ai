"""Scripted plan models for `AI_MODEL=test`, so a local generation works with no keys.

`manifest_model` builds a valid manifest from the shortlist: shortlisted dishes and snacks in
turn, plus one new dish that nests a new component (and a shortlisted one, when there is one), so
every run exercises new recipes and household-only ingredients. `recipes_model` writes whatever
recipes were requested. Both see the run's context directly instead of parsing the prompt.

Prompts that script a path:

- "fail-test": the manifest call raises, so the run ends failed.
- "repair-test": the first manifest drops a meal, so validation fails; the repair call returns
  the full manifest, and the run ends ready.
- "repair-fail-test": the repair call drops the meal again, so the run ends failed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from catalog.models import Category, RecipeKind
from planning.models import MealSlot

from .agents import TEST
from .manifest import (
    ComponentUse,
    DraftRepair,
    IngredientUse,
    MealPick,
    NewRecipe,
    PlanManifest,
    RecipeBatch,
    RecipeRequest,
    StepText,
)

if TYPE_CHECKING:
    from .generation import Context

FAIL_PROMPT = "fail-test"
REPAIR_PROMPT = "repair-test"
REPAIR_FAIL_PROMPT = "repair-fail-test"
TEST_COMPONENT = "callie-sauce"
TEST_DISH = "callie-bowl"
TEST_SNACK = "callie-snack"
DISHES_USED = 8
SNACKS_USED = 3
# Made-up, so it is new to every household.
NEW_INGREDIENT = "Yuzu kosho"


class ScriptedFailure(RuntimeError):
    """The test model's stand-in for a provider error."""


def _respond(info: AgentInfo, output) -> ModelResponse:
    return ModelResponse(
        parts=[ToolCallPart(info.output_tools[0].name, output.model_dump(mode="json"))]
    )


def build_manifest(context: Context) -> PlanManifest:
    snapshot = context.snapshot
    coverage = snapshot.coverage
    dishes = [s.recipe_id for s in context.shortlist if s.kind == RecipeKind.DISH][:DISHES_USED]
    snacks = [s.recipe_id for s in context.shortlist if s.kind == RecipeKind.SNACK][:SNACKS_USED]
    requests = [
        RecipeRequest(key=TEST_COMPONENT, kind=RecipeKind.COMPONENT, title="Callie's yuzu sauce"),
        RecipeRequest(key=TEST_DISH, kind=RecipeKind.DISH, title="Callie's yuzu grain bowl"),
    ]
    if not snacks and coverage.snacks_per_day:
        requests.append(
            RecipeRequest(key=TEST_SNACK, kind=RecipeKind.SNACK, title="Callie's snack plate")
        )

    meals: list[MealPick] = []
    turn = 0
    for day in range(coverage.days):
        for slot in coverage.meals:
            if slot == MealSlot.SNACK:
                for index in range(coverage.snacks_per_day):
                    if snacks:
                        pick = {"recipe_id": snacks[(day + index) % len(snacks)]}
                    else:
                        pick = {"new_recipe": TEST_SNACK}
                    meals.append(MealPick(day=day, slot=slot, **pick))
            elif not dishes or turn % (len(dishes) + 1) == 0:
                meals.append(MealPick(day=day, slot=slot, new_recipe=TEST_DISH))
                turn += 1
            else:
                recipe_id = dishes[turn % (len(dishes) + 1) - 1]
                meals.append(MealPick(day=day, slot=slot, recipe_id=recipe_id))
                turn += 1
    if not any(meal.new_recipe == TEST_DISH for meal in meals):
        # A snack-only request has no dish. Generation drops the new component if nothing
        # uses it.
        requests = [r for r in requests if r.key != TEST_DISH]

    cook_days = sorted({0, *snapshot.cook_days}) or [0]
    if not snapshot.cook_days and coverage.days > 4:
        cook_days.append(coverage.days // 2)
    return PlanManifest(
        name="Callie's test plan", cook_days=cook_days, meals=meals, new_recipes=requests
    )


def _prompt(context: Context) -> str:
    return context.snapshot.prompt.strip().casefold()


def drop_a_meal(manifest: PlanManifest) -> PlanManifest:
    """The manifest without its last meal, so validation reports a missing meal. A manifest with
    one meal is left as it is."""
    if len(manifest.meals) < 2:
        return manifest
    return manifest.model_copy(update={"meals": manifest.meals[:-1]})


def manifest_model(context: Context) -> FunctionModel:
    def plan(messages, info: AgentInfo) -> ModelResponse:
        prompt = _prompt(context)
        if prompt == FAIL_PROMPT:
            raise ScriptedFailure("The scripted plan model was asked to fail.")
        manifest = build_manifest(context)
        if prompt in (REPAIR_PROMPT, REPAIR_FAIL_PROMPT):
            manifest = drop_a_meal(manifest)
        return _respond(info, manifest)

    return FunctionModel(plan, model_name=TEST)


def repair_model(context: Context) -> FunctionModel:
    """Returns the full scripted manifest, reusing every new recipe already written. With
    "repair-fail-test" it drops the meal again."""

    def repair(messages, info: AgentInfo) -> ModelResponse:
        fixed = build_manifest(context)
        if _prompt(context) == REPAIR_FAIL_PROMPT:
            fixed = drop_a_meal(fixed)
        return _respond(info, DraftRepair(manifest=fixed))

    return FunctionModel(repair, model_name=TEST)


def _storage(context: Context) -> str:
    slugs = [rule["slug"] for rule in context.storage_rules]
    return "cooked-leftovers" if "cooked-leftovers" in slugs else slugs[0]


def build_recipe(context: Context, request: RecipeRequest, new_components: list[dict]) -> NewRecipe:
    steps = [
        StepText(text="Prep the ingredients.", active_minutes=10),
        StepText(text="Cook and portion.", active_minutes=15, hands_off_minutes=10),
    ]
    if request.kind == RecipeKind.COMPONENT:
        return NewRecipe(
            key=request.key,
            title=request.title,
            summary="A bright, salty sauce for bowls.",
            yield_amount=600,
            yield_unit="g",
            serving_amount=60,
            storage=_storage(context),
            ingredients=[
                IngredientUse(
                    name=NEW_INGREDIENT, amount=40, unit="g", category=Category.CONDIMENTS_SAUCES
                ),
                IngredientUse(name="Water", amount=500, unit="mL"),
            ],
            steps=steps,
        )

    components = [
        ComponentUse(new_recipe=item["key"], amount=240, unit="g") for item in new_components
    ]
    for summary in context.components[:1]:
        amount = 4 if summary.yield_unit == "count" else 200
        components.append(
            ComponentUse(recipe_id=summary.recipe_id, amount=amount, unit=summary.yield_unit)
        )
    return NewRecipe(
        key=request.key,
        title=request.title,
        summary=request.brief or "A simple prep-ahead meal.",
        yield_amount=4,
        yield_unit="count",
        storage=_storage(context),
        ingredients=[IngredientUse(name="Carrot", amount=200, unit="g", category=Category.PRODUCE)],
        components=components,
        steps=steps,
    )


def recipes_model(
    context: Context, requests: list[RecipeRequest], new_components: list[dict]
) -> FunctionModel:
    def write(messages, info: AgentInfo) -> ModelResponse:
        recipes = [build_recipe(context, request, new_components) for request in requests]
        return _respond(info, RecipeBatch(recipes=recipes))

    return FunctionModel(write, model_name=TEST)
