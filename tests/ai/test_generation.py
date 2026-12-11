"""Plan draft generation (#57): the manifest, filling gaps, and the one-transaction draft write.

Every run uses `AI_MODEL=test`: the scripted FunctionModels in `ai.scripted`, or a test's own
manifest or recipes through them. Nothing reaches a provider.
"""

import json
import shutil
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from accounts.models import HouseholdMember
from ai import agents, generation, scripted, validation
from ai.manifest import (
    MEAL_RECIPE,
    ComponentUse,
    IngredientUse,
    MealPick,
    NewRecipe,
    PlanManifest,
    RecipeBatch,
    RecipeRequest,
    StepText,
)
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import cancel_run, start_run
from ai.validation import DraftError
from ai.work import WENT_WRONG, execute_run
from catalog.models import (
    Equipment,
    Ingredient,
    OwnedEquipment,
    ProvenanceSource,
    Recipe,
    RecipeComponent,
    RecipeKind,
    StorageRule,
)
from planning.models import MealSlot, PlanTemplate
from planning.services.batches import PlanView, compute_batches
from planning.services.shopping import grocery_estimate

from .test_shortlist import component, dish, ingredient, recipe, version

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def rule():
    return StorageRule.objects.create(slug="cooked-leftovers", food_type="Cooked", fridge_days=4)


@pytest.fixture
def eaters(home):
    return [
        HouseholdMember.objects.create(household=home, name="Me", is_owner=True),
        HouseholdMember.objects.create(household=home, name="Kid", portion_size=Decimal("0.5")),
    ]


@pytest.fixture
def library(rule):
    """Two dishes, a snack, and a component (gram yield, 100 g servings)."""
    rice = component("rice", rule, ingredients=[ingredient("rice")])
    return {
        "rice": rice,
        "curry": dish("curry", rule, components=[rice]),
        "soup": dish("soup", rule),
        "apple": version(recipe("apple", "snack"), rule),
    }


def generate(household, **fields):
    request = PlanRequest(**{"days": 3, "meals": ["dinner"], **fields})
    run = start_run(household, RunKind.NEW_PLAN, request, actor=household.owner)
    execute_run(run.pk)
    run.refresh_from_db()
    return run


def counts():
    return (
        PlanTemplate.objects.count(),
        Recipe.objects.count(),
        Ingredient.objects.count(),
    )


def use_manifest(monkeypatch, make):
    """Replace the scripted manifest with `make(context)`."""
    monkeypatch.setattr(scripted, "build_manifest", make)


def use_recipes(monkeypatch, make):
    """Replace each scripted recipe with `make(context, request)`."""
    monkeypatch.setattr(scripted, "build_recipe", lambda ctx, req, comps: make(ctx, req))


def steps():
    return [StepText(text="Cook.", active_minutes=5)]


def new_dish(key, **fields):
    return NewRecipe(
        **{
            "key": key,
            "title": key.title(),
            "yield_amount": 4,
            "yield_unit": "count",
            "storage": "cooked-leftovers",
            "ingredients": [IngredientUse(name="Rice", amount=100, unit="g")],
            "steps": steps(),
            **fields,
        }
    )


# A whole run


@pytest.fixture
def seeded(tmp_path):
    root = tmp_path / "seed"
    shutil.copytree(Path(settings.BASE_DIR) / "seed", root)
    for path in root.rglob("*.yaml"):
        path.write_text(path.read_text().replace("reviewed: false", "reviewed: true"))
    call_command("load_seed", "--seed-dir", str(root), stdout=StringIO(), stderr=StringIO())


def test_seven_day_request_on_the_seed_ends_ready_with_a_draft(home, eaters, seeded):
    home.snacks = 2
    home.save()
    OwnedEquipment.objects.bulk_create(
        OwnedEquipment(household=home, equipment=item) for item in Equipment.objects.all()
    )

    run = generate(home, days=7, meals=["breakfast", "lunch", "dinner", "snack"])

    assert run.state == RunState.READY, run.error
    draft = run.draft
    assert draft.is_draft and draft.household == home and draft.days == 7
    assert 0 in draft.cook_days
    meals = list(draft.meals.all())
    assert len(meals) == 7 * (3 + 2)
    assert {(m.day, m.slot) for m in meals} == {
        (day, slot) for day in range(7) for slot in MealSlot.values
    }
    assert all(m.servings_override is None for m in meals)
    assert all(set(m.eaters.all()) == set(eaters) for m in meals)

    new = Recipe.objects.filter(owner=home)
    assert set(new.values_list("pk", flat=True)) == set(run.draft_meta["recipes"])
    assert {r.kind for r in new} == {RecipeKind.DISH, RecipeKind.COMPONENT}
    assert all(r.provenance_source == ProvenanceSource.AI for r in new)
    bowl = new.get(kind=RecipeKind.DISH).versions.get()
    assert bowl.sealed and bowl.household == home
    children = {line.child.recipe.kind for line in RecipeComponent.objects.filter(parent=bowl)}
    assert children == {RecipeKind.COMPONENT}
    assert RecipeComponent.objects.filter(parent=bowl).count() == 2  # new and shortlisted

    made = Ingredient.objects.filter(owner=home)
    assert [i.name for i in made] == [scripted.NEW_INGREDIENT]
    assert made.get().provenance["note"] == generation.NEW_INGREDIENT_NOTE
    assert not made.get().reviewed
    assert run.draft_meta["ingredients"] == [made.get().pk]
    # Known names match the catalog instead of making new ingredients.
    assert bowl.ingredients.get().ingredient.owner is None

    batches, errors = compute_batches(PlanView.from_template(draft))
    assert errors == [] and batches
    assert grocery_estimate(draft)
    assert run.requests == 2  # the manifest, then one chunk of new recipes
    assert run.model_names == ["test"]


def test_one_day_request_with_snacks(home, eaters, library):
    home.snacks = 2
    home.save()

    run = generate(home, days=1, meals=["lunch", "snack"])

    assert run.state == RunState.READY, run.error
    meals = list(run.draft.meals.order_by("slot", "slot_index"))
    assert [(m.slot, m.slot_index) for m in meals] == [
        ("lunch", 0),
        ("snack", 0),
        ("snack", 1),
    ]
    assert meals[1].recipe_version == library["apple"]


def test_new_snack_when_none_is_shortlisted(home, eaters, rule):
    dish("soup", rule)

    run = generate(home, days=2, meals=["snack"])

    assert run.state == RunState.READY, run.error
    kinds = set(Recipe.objects.filter(owner=home).values_list("kind", flat=True))
    assert kinds == {RecipeKind.SNACK, RecipeKind.COMPONENT}


def test_requested_eaters_and_cook_days_are_used(home, eaters, library):
    me, kid = eaters

    run = generate(home, days=4, eaters=[kid.pk], cook_days=[0, 2])

    assert run.state == RunState.READY, run.error
    assert run.draft.cook_days == [0, 2]
    assert {tuple(m.eaters.all()) for m in run.draft.meals.all()} == {(kid,)}


# Model calls and transactions


def test_model_calls_run_outside_any_transaction(home, eaters, library, monkeypatch):
    seen = []
    build = scripted.build_manifest

    def manifest_model(context):
        async def plan(messages, info):
            seen.append(await sync_to_async(lambda: connection.in_atomic_block)())
            return scripted._respond(info, build(context))

        return FunctionModel(plan)

    monkeypatch.setattr(scripted, "manifest_model", manifest_model)

    assert generate(home).state == RunState.READY
    assert seen == [False]


def test_fail_test_prompt_ends_failed_and_writes_nothing(home, eaters, library):
    before = counts()

    run = generate(home, prompt="fail-test")

    assert run.state == RunState.FAILED
    assert run.error == WENT_WRONG
    assert run.draft is None
    assert counts() == before


def test_cancel_during_the_run_writes_nothing(home, eaters, library, monkeypatch):
    before = counts()
    build = scripted.build_recipe
    run_ids = []

    def recipes_model(context, requests, new_components):
        async def write(messages, info):
            run = await sync_to_async(GenerationRun.objects.get)(pk=run_ids[0])
            await sync_to_async(cancel_run)(run)
            recipes = [build(context, r, new_components) for r in requests]
            return scripted._respond(info, RecipeBatch(recipes=recipes))

        return FunctionModel(write)

    monkeypatch.setattr(scripted, "recipes_model", recipes_model)
    request = PlanRequest(days=2, meals=["dinner"])
    run = start_run(home, RunKind.NEW_PLAN, request, actor=home.owner)
    run_ids.append(run.pk)
    execute_run(run.pk)
    run.refresh_from_db()

    assert run.state == RunState.CANCELLED
    assert counts() == before


# The manifest is checked in Python


def _manifest(context, meals, new_recipes=(), cook_days=(0,)):
    return PlanManifest(cook_days=list(cook_days), meals=meals, new_recipes=list(new_recipes))


def every_dinner(days=3, **pick):
    """A dinner pick for each day of the default three-day request, so the draft validates."""
    return [MealPick(day=day, slot="dinner", **pick) for day in range(days)]


@pytest.mark.parametrize("whose", ["other household", "made up"])
def test_unknown_recipe_id_is_never_accepted(
    home, eaters, library, other, rule, monkeypatch, whose
):
    bad = dish("theirs", rule, household=other).recipe_id if whose == "other household" else 999
    use_manifest(
        monkeypatch, lambda ctx: _manifest(ctx, [MealPick(day=0, slot="dinner", recipe_id=bad)])
    )
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "wasn't on its list" in run.error
    assert counts() == before


@pytest.mark.parametrize(
    ("pick", "message"),
    [
        ({"day": 0, "slot": "dinner", "new_recipe": "ghost"}, "never asked for"),
        ({"day": 0, "slot": "lunch", "recipe_id": "soup"}, "wasn't requested"),
        ({"day": 5, "slot": "dinner", "recipe_id": "soup"}, "outside the plan"),
        ({"day": 0, "slot": "dinner", "recipe_id": "soup", "eaters": "stranger"}, "outside the"),
    ],
)
def test_bad_meal_picks_fail(home, eaters, library, other, monkeypatch, pick, message):
    stranger = HouseholdMember.objects.create(household=other, name="Them", is_owner=True)
    pick = dict(pick)
    if pick.get("recipe_id") == "soup":
        pick["recipe_id"] = library["soup"].recipe_id
    if pick.get("eaters") == "stranger":
        pick["eaters"] = [stranger.pk]
    use_manifest(monkeypatch, lambda ctx: _manifest(ctx, [MealPick(**pick)]))

    run = generate(home)

    assert run.state == RunState.FAILED
    assert message in run.error


# Every meal needs a recipe (the Haiku 5.5 eval's only plan failure)


def test_schema_requires_a_recipe_on_every_meal():
    """Required in the schema, so strict structured output can't leave it out."""
    meal = PlanManifest.model_json_schema()["$defs"]["MealPick"]

    assert "recipe" in meal["required"]
    assert "recipe_id" not in meal["properties"] and "new_recipe" not in meal["properties"]
    shapes = [item["$ref"].rsplit("/", 1)[1] for item in meal["properties"]["recipe"]["anyOf"]]
    assert shapes == ["ShortlistedRecipe", "RequestedRecipe"]


@pytest.mark.parametrize(
    "meal",
    [
        {"day": 4, "slot": "dinner"},
        {"day": 4, "slot": "dinner", "recipe": {}},
        {"day": 4, "slot": "dinner", "recipe": None},
        {"day": 4, "slot": "dinner", "recipe_id": None, "new_recipe": None},
    ],
)
def test_a_meal_with_no_recipe_names_the_meal_and_the_fix(meal):
    with pytest.raises(ValidationError) as caught:
        PlanManifest.model_validate({"cook_days": [0], "meals": [meal]})

    [error] = caught.value.errors()
    assert error["loc"] == ("meals", 0)
    assert error["msg"] == f"Value error, Day 4 dinner has no recipe. {MEAL_RECIPE}"
    assert "not both" not in error["msg"]


def test_a_meal_with_two_recipes_says_keep_one():
    with pytest.raises(ValidationError, match="Day 0 dinner has both recipe_id and new_recipe"):
        MealPick(day=0, slot="dinner", recipe_id=1, new_recipe="bowl")


def test_meals_take_either_recipe_shape():
    nested = MealPick.model_validate({"day": 0, "slot": "dinner", "recipe": {"recipe_id": 3}})
    flat = MealPick(day=1, slot="lunch", new_recipe="bowl")

    assert (nested.recipe_id, nested.new_recipe) == (3, None)
    assert (flat.recipe_id, flat.new_recipe) == (None, "bowl")
    assert flat.model_dump(mode="json")["recipe"] == {"new_recipe": "bowl"}


def test_a_component_with_no_recipe_says_so():
    with pytest.raises(ValidationError, match="This component has no recipe. Give recipe_id"):
        ComponentUse(amount=1, unit="g")


def _no_recipe_then(context, fixed: bool, prompts: list):
    """A manifest model whose first answer leaves day 2's dinner without a recipe, like Haiku
    5.5 did. Its retry is fixed or repeats the mistake. Records each retry prompt."""

    def plan(messages, info):
        prompts.extend(
            json.dumps(part.content)
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.outcome == "retried"
        )
        manifest = scripted.build_manifest(context).model_dump(mode="json")
        if not prompts or not fixed:
            del manifest["meals"][2]["recipe"]
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, manifest)])

    return FunctionModel(plan)


def test_a_meal_with_no_recipe_is_retried_with_the_right_message(
    home, eaters, library, monkeypatch
):
    prompts = []
    monkeypatch.setattr(scripted, "manifest_model", lambda ctx: _no_recipe_then(ctx, True, prompts))

    run = generate(home)

    assert run.state == RunState.READY
    [prompt] = prompts
    [error] = json.loads(prompt)
    assert error["loc"] == ["meals", 2]
    assert error["msg"] == f"Value error, Day 2 dinner has no recipe. {MEAL_RECIPE}"
    assert "not both" not in prompt


def test_a_meal_still_without_a_recipe_fails_and_writes_nothing(home, eaters, library, monkeypatch):
    prompts = []
    monkeypatch.setattr(
        scripted, "manifest_model", lambda ctx: _no_recipe_then(ctx, False, prompts)
    )
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert run.error == WENT_WRONG
    assert len(prompts) == 1
    assert counts() == before


def test_at_most_twelve_new_recipes(home, eaters, library, monkeypatch):
    requests = [RecipeRequest(key=f"n{i}", kind="dish", title=f"New {i}") for i in range(13)]
    use_manifest(
        monkeypatch,
        lambda ctx: _manifest(
            ctx, [MealPick(day=0, slot="dinner", new_recipe="n0")], new_recipes=requests
        ),
    )

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "limit is 12" in run.error
    assert run.requests == 1  # stopped before writing any recipe


def test_at_most_twenty_four_recipes(home, eaters, rule, monkeypatch):
    dishes = [dish(f"dish-{n:02}", rule) for n in range(14)]
    requests = [RecipeRequest(key=f"n{i}", kind="dish", title=f"New {i}") for i in range(11)]
    meals = [
        MealPick(day=n % 7, slot="dinner", recipe_id=v.recipe_id) for n, v in enumerate(dishes)
    ]
    meals += [MealPick(day=0, slot="dinner", new_recipe=r.key) for r in requests]
    use_manifest(monkeypatch, lambda ctx: _manifest(ctx, meals, new_recipes=requests))

    run = generate(home, days=7)

    assert run.state == RunState.FAILED
    assert "uses 25 recipes; the limit is 24" in run.error


def test_new_recipes_fill_in_chunks(home, eaters, library, monkeypatch):
    requests = [RecipeRequest(key=f"n{i}", kind="dish", title=f"New {i}") for i in range(7)]
    use_manifest(
        monkeypatch,
        lambda ctx: _manifest(
            ctx,
            [MealPick(day=i % 3, slot="dinner", new_recipe=r.key) for i, r in enumerate(requests)],
            new_recipes=requests,
        ),
    )
    use_recipes(monkeypatch, lambda ctx, req: new_dish(req.key))

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert run.requests == 1 + 2  # manifest, then chunks of 6 and 1
    assert Recipe.objects.filter(owner=home).count() == 7
    # "Rice" matches the shortlist's rice ingredient; nothing new is made.
    assert run.draft_meta["ingredients"] == []


def test_unused_new_recipes_are_not_written(home, eaters, library, monkeypatch):
    requests = [
        RecipeRequest(key="used", kind="dish", title="Used"),
        RecipeRequest(key="spare", kind="dish", title="Spare"),
    ]
    use_manifest(
        monkeypatch,
        lambda ctx: _manifest(ctx, every_dinner(new_recipe="used"), new_recipes=requests),
    )
    use_recipes(monkeypatch, lambda ctx, req: new_dish(req.key))

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert list(Recipe.objects.filter(owner=home).values_list("slug", flat=True)) == ["used"]


# New recipes are checked in Python


def _one_new_dish(monkeypatch, recipe, extra_requests=()):
    requests = [RecipeRequest(key="new", kind="dish", title="New"), *extra_requests]
    use_manifest(
        monkeypatch,
        lambda ctx: _manifest(ctx, every_dinner(new_recipe="new"), new_recipes=requests),
    )
    use_recipes(monkeypatch, lambda ctx, req: recipe if req.key == "new" else new_dish(req.key))


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"components": [ComponentUse(recipe_id=999_999, amount=1, unit="g")]}, "wasn't on"),
        ({"components": [ComponentUse(new_recipe="nope", amount=1, unit="g")]}, "new component"),
        ({"storage": "made-up"}, "storage rule"),
        ({"equipment": [999_999]}, "equipment"),
        ({"yield_unit": "g"}, "should yield servings"),
        (
            {"ingredients": [IngredientUse(name="Rice", amount=1, unit="cup")]},
            "measured Rice in cup, but it's measured in grams and can't be converted",
        ),
    ],
)
def test_bad_new_recipe_fails_and_writes_nothing(
    home, eaters, library, monkeypatch, fields, message
):
    _one_new_dish(monkeypatch, new_dish("new", **fields))
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert message in run.error
    assert counts() == before


def test_new_components_that_loop_fail(home, eaters, library, monkeypatch):
    loop = [
        RecipeRequest(key="a", kind="component", title="A"),
        RecipeRequest(key="b", kind="component", title="B"),
    ]

    def make(ctx, req):
        if req.key == "new":
            return new_dish("new", components=[ComponentUse(new_recipe="a", amount=1, unit="g")])
        other = "b" if req.key == "a" else "a"
        return new_dish(
            req.key,
            yield_unit="g",
            yield_amount=100,
            serving_amount=10,
            components=[ComponentUse(new_recipe=other, amount=1, unit="g")],
        )

    _one_new_dish(monkeypatch, None, loop)
    use_recipes(monkeypatch, make)

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "loop" in run.error


def test_units_are_converted_to_stored_amounts(home, eaters, library, monkeypatch):
    rice = library["rice"]
    recipe = new_dish(
        "new",
        ingredients=[
            IngredientUse(name="rice", amount=1, unit="lb"),
            IngredientUse(name="Fish sauce", amount=2, unit="tbsp"),
        ],
        components=[ComponentUse(recipe_id=rice.recipe_id, amount=Decimal("0.5"), unit="kg")],
    )
    _one_new_dish(monkeypatch, recipe)

    run = generate(home)

    assert run.state == RunState.READY, run.error
    version = Recipe.objects.get(owner=home).versions.get()
    lines = {line.ingredient.name: line for line in version.ingredients.all()}
    assert lines["Rice"].amount == Decimal("453.592") and lines["Rice"].unit == "g"
    assert lines["Fish sauce"].amount == Decimal("29.574") and lines["Fish sauce"].unit == "mL"
    assert lines["Fish sauce"].ingredient.owner == home
    assert version.components.get().amount == Decimal("500.000")


# The write is one transaction


def test_validation_errors_roll_everything_back(home, eaters, library, monkeypatch):
    monkeypatch.setattr(
        validation,
        "validate_draft",
        lambda draft, snapshot: [DraftError("bad", "draft", "Something is off.")],
    )
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "Something is off." in run.error
    assert counts() == before
    assert run.draft is None and run.draft_meta == {}


def test_calculation_errors_roll_everything_back(home, eaters, library, monkeypatch):
    soup = library["soup"].recipe_id
    use_manifest(
        monkeypatch,
        lambda ctx: PlanManifest(
            cook_days=[1],
            meals=every_dinner(recipe_id=soup),
            new_recipes=[RecipeRequest(key="new", kind="dish", title="New")],
        ),
    )
    use_recipes(monkeypatch, lambda ctx, req: new_dish(req.key))
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "before the first cook day" in run.error
    assert counts() == before


def test_test_delay_slows_each_model_step(home, eaters, library, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(agents.asyncio, "sleep", sleep)
    with override_settings(AI_TEST_DELAY_MS=250):
        run = generate(home)

    assert run.state == RunState.READY, run.error
    assert waits == [0.25, 0.25]  # the manifest, then one chunk of new recipes


# Review round 1: matching, units, chunk size, slugs


def shared_ingredient(slug, name, dimension, aliases=(), **fields):
    return Ingredient.objects.create(
        slug=slug,
        name=name,
        aliases=list(aliases),
        category="produce",
        unit_dimension=dimension,
        **fields,
    )


def test_names_match_catalog_names_and_aliases_ignoring_case_and_spacing(
    home, eaters, library, monkeypatch
):
    onion = shared_ingredient("yellow-onion", "Yellow onion", "count", aliases=["onion"])
    oil = shared_ingredient("olive-oil", "Olive oil", "volume")
    _one_new_dish(
        monkeypatch,
        new_dish(
            "new",
            ingredients=[
                IngredientUse(name="Onion", amount=1, unit="count"),
                IngredientUse(name="  OLIVE   oil ", amount=15, unit="mL"),
            ],
        ),
    )

    run = generate(home)

    assert run.state == RunState.READY, run.error
    version = Recipe.objects.get(owner=home).versions.get()
    assert {line.ingredient for line in version.ingredients.all()} == {onion, oil}
    assert not Ingredient.objects.filter(owner=home).exists()
    assert run.draft_meta["ingredients"] == []


def test_a_mass_amount_for_a_counted_item_is_converted(home, eaters, library, monkeypatch):
    garlic = shared_ingredient(
        "garlic", "Garlic clove", "count", aliases=["garlic"], portion_grams=Decimal(3)
    )
    _one_new_dish(
        monkeypatch,
        new_dish("new", ingredients=[IngredientUse(name="garlic", amount=10, unit="g")]),
    )

    run = generate(home)

    assert run.state == RunState.READY, run.error
    line = Recipe.objects.get(owner=home).versions.get().ingredients.get()
    assert line.ingredient == garlic
    assert line.amount == Decimal("3.333") and line.unit == "count"


def test_an_amount_that_cant_convert_fails_once_its_chunk_returns(
    home, eaters, library, monkeypatch
):
    shared_ingredient("garlic", "Garlic clove", "count", aliases=["garlic"])  # no portion weight
    _one_new_dish(
        monkeypatch,
        new_dish("new", ingredients=[IngredientUse(name="garlic", amount=10, unit="g")]),
    )
    saves = []
    monkeypatch.setattr(generation, "write_draft", lambda *args: saves.append(args))
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "measured garlic in g, but it's measured in a count and can't be converted" in run.error
    assert saves == []  # it failed before the save
    assert counts() == before


def test_new_recipes_see_catalog_units(home, eaters, library, monkeypatch):
    prompts = []
    build = scripted.build_recipe

    def recipes_model(context, requests, new_components):
        def write(messages, info):
            prompts.append(messages[-1].parts[-1].content)
            recipes = [build(context, r, new_components) for r in requests]
            return scripted._respond(info, RecipeBatch(recipes=recipes))

        return FunctionModel(write)

    monkeypatch.setattr(scripted, "recipes_model", recipes_model)

    assert generate(home).state == RunState.READY
    assert '{"name": "Rice", "unit": "g"}' in prompts[0]


def edit_recipe_replies(monkeypatch, edit):
    """Pass each recipe call's scripted reply through `edit(call, recipes)`, where `call` counts
    from 0. Returns the keys each call asked for."""
    asked = []
    build = scripted.build_recipe

    def recipes_model(context, requests, new_components):
        def write(messages, info):
            asked.append([r.key for r in requests])
            recipes = [build(context, r, new_components) for r in requests]
            return scripted._respond(info, RecipeBatch(recipes=edit(len(asked) - 1, recipes)))

        return FunctionModel(write)

    monkeypatch.setattr(scripted, "recipes_model", recipes_model)
    return asked


def test_recipes_nobody_asked_for_are_dropped(home, eaters, library, monkeypatch):
    asked = edit_recipe_replies(monkeypatch, lambda call, recipes: [*recipes, new_dish("ghost")])

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert asked == [[scripted.TEST_COMPONENT, scripted.TEST_DISH]]
    assert run.requests == 2  # the manifest and one recipe call: no retry
    assert not Recipe.objects.filter(owner=home, versions__title="Ghost").exists()


def test_a_repeated_recipe_keeps_the_first(home, eaters, library, monkeypatch):
    def repeat(call, recipes):
        return [*recipes, recipes[-1].model_copy(update={"title": "Second copy"})]

    edit_recipe_replies(monkeypatch, repeat)

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert run.requests == 2
    titles = set(Recipe.objects.filter(owner=home).values_list("versions__title", flat=True))
    assert "Second copy" not in titles


def test_a_missing_recipe_is_asked_for_once_more(home, eaters, library, monkeypatch):
    def drop_dish(call, recipes):
        return [r for r in recipes if r.key != scripted.TEST_DISH] if call == 0 else recipes

    asked = edit_recipe_replies(monkeypatch, drop_dish)

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert asked == [[scripted.TEST_COMPONENT, scripted.TEST_DISH], [scripted.TEST_DISH]]
    assert run.requests == 3  # the retry counts in the run's usage


def test_a_recipe_still_missing_after_the_retry_fails_the_run(home, eaters, library, monkeypatch):
    def never_the_dish(call, recipes):
        return [r for r in recipes if r.key != scripted.TEST_DISH] or [new_dish("ghost")]

    asked = edit_recipe_replies(monkeypatch, never_the_dish)
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "Callie wrote different recipes than it asked for." in run.error
    assert asked == [[scripted.TEST_COMPONENT, scripted.TEST_DISH], [scripted.TEST_DISH]]
    assert run.requests == 3
    assert counts() == before


def test_twelve_new_recipes_leave_room_under_the_request_limit(home, eaters, library, monkeypatch):
    requests = [RecipeRequest(key=f"n{i}", kind="dish", title=f"New {i}") for i in range(12)]
    use_manifest(
        monkeypatch,
        lambda ctx: _manifest(
            ctx,
            [MealPick(day=i % 3, slot="dinner", new_recipe=r.key) for i, r in enumerate(requests)],
            new_recipes=requests,
        ),
    )
    use_recipes(monkeypatch, lambda ctx, req: new_dish(req.key))

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert run.requests == 3
    # Room for one output retry and #29's repair call.
    assert run.requests + 2 <= settings.AI_RUN_REQUEST_LIMIT


def test_titles_become_valid_slugs(home, eaters, library, monkeypatch):
    _one_new_dish(monkeypatch, new_dish("new", title="Callie_bowl #1 – über_spicy__"))
    Recipe.objects.create(
        owner=home, slug="callie-bowl-1-uber-spicy", kind="dish", provenance_source="user"
    )

    run = generate(home)

    assert run.state == RunState.READY, run.error
    assert Recipe.objects.filter(owner=home, provenance_source=ProvenanceSource.AI).get().slug == (
        "callie-bowl-1-uber-spicy-2"
    )
