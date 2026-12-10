"""Full-draft validation and the one repair call (#29).

`validate_draft` is checked on hand-built drafts; the repair path runs whole generation runs on
`AI_MODEL=test` with the scripted prompts or a test's own repair model. Nothing reaches a
provider.
"""

from collections import defaultdict
from decimal import Decimal

import pytest
from asgiref.sync import sync_to_async
from django.db import connection
from django.test import override_settings
from pydantic_ai.models.function import FunctionModel

from accounts.models import HouseholdMember
from ai import scripted, validation
from ai.manifest import (
    DraftRepair,
    IngredientUse,
    MealPick,
    NewRecipe,
    PlanManifest,
    RecipeRequest,
    StepText,
)
from ai.models import RunState
from ai.validation import validate_draft
from ai.work import OVER_LIMIT
from catalog.models import Equipment, ExclusionTag, Ingredient, OwnedEquipment, Recipe, StorageRule
from planning.models import PlanTemplate, TemplateMeal

from .test_generation import counts, every_dinner, generate, use_manifest, use_recipes
from .test_shortlist import component, dish, ingredient, recipe, snapshot, version

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def rule():
    return StorageRule.objects.create(slug="cooked-leftovers", food_type="Cooked", fridge_days=4)


@pytest.fixture
def eaters(home):
    return [
        HouseholdMember.objects.create(household=home, name="Me", is_owner=True),
        HouseholdMember.objects.create(
            household=home, name="Kid", position=1, portion_size=Decimal("0.5")
        ),
    ]


@pytest.fixture
def soup(rule):
    return dish("soup", rule, ingredients=[ingredient("lentils")])


def draft(home, meals, days=3, cook_days=(0,)):
    """A draft from (day, slot, version, eaters) tuples."""
    template = PlanTemplate.objects.create(
        household=home, name="Draft", days=days, cook_days=list(cook_days), is_draft=True
    )
    taken = defaultdict(int)
    for day, slot, version_, people in meals:
        row = TemplateMeal.objects.create(
            template=template,
            recipe_version=version_,
            day=day,
            slot=slot,
            slot_index=taken[(day, slot)],
        )
        taken[(day, slot)] += 1
        row.eaters.set(people)
    return template


def dinners(version_, eaters, days=3):
    return [(day, "dinner", version_, eaters) for day in range(days)]


def codes(errors):
    return [error.code for error in errors]


# validate_draft


def test_a_complete_draft_passes(home, eaters, soup):
    assert validate_draft(draft(home, dinners(soup, eaters)), snapshot(home)) == []


def test_snacks_and_every_eater_are_required(home, eaters, soup, rule):
    home.snacks = 2
    home.save()
    me, kid = eaters
    apple = version(recipe("apple", "snack"), rule)
    meals = [
        (0, "dinner", soup, [me]),
        (0, "snack", apple, eaters),
    ]

    errors = validate_draft(
        draft(home, meals, days=1), snapshot(home, days=1, meals=["dinner", "snack"])
    )

    assert [(e.code, e.target, e.message) for e in errors] == [
        ("missing_meal", f"slot:0:dinner:member:{kid.pk}", "Day 1 dinner: Kid needs a meal."),
        ("missing_meal", f"slot:0:snack:member:{me.pk}", "Day 1 snack: Me needs 1 more snack."),
        ("missing_meal", f"slot:0:snack:member:{kid.pk}", "Day 1 snack: Kid needs 1 more snack."),
    ]


def test_shape_slot_and_eater_errors(home, eaters, soup):
    me, kid = eaters
    meals = [*dinners(soup, [me]), (0, "lunch", soup, [me]), (1, "dinner", soup, [kid])]

    errors = validate_draft(
        draft(home, meals, days=4, cook_days=(0, 5)), snapshot(home, eaters=[me.pk])
    )

    assert codes(errors) == ["days", "cook_day", "slot", "eater"]
    assert errors[2].target == "meal:0:lunch:0"
    assert errors[3].message == "Day 2 dinner has an eater who isn't in this request."


def test_plan_errors_keep_their_codes(home, eaters, soup):
    errors = validate_draft(draft(home, dinners(soup, eaters), cook_days=(1,)), snapshot(home))

    assert codes(errors) == ["no_cook_day"]
    assert errors[0].target == "meal:0:dinner:0"


def test_a_valid_shape_alone_never_passes(home, eaters, soup, rule):
    """Every meal points at a real recipe with the right eaters, but the recipe needs a blender
    the household doesn't have and has sesame, which the household can't eat."""
    home.allergens = [{"name": "Sesame", "custom": False}]
    home.save()
    blender = Equipment.objects.create(slug="blender", name="Blender")
    sauce = component("sauce", rule, ingredients=[ingredient("tahini", ["sesame"])])
    blended = component("blended", rule, components=[sauce], equipment=[blender])
    bowl = dish("bowl", rule, components=[blended])

    errors = validate_draft(draft(home, dinners(bowl, eaters)), snapshot(home))

    assert codes(errors) == ["firm_exclusion"] * 3 + ["equipment"] * 3
    assert errors[0].message == (
        "Day 1 dinner: Bowl has Tahini, which breaks the household's Sesame exclusion."
    )
    assert errors[3].message == (
        "Day 1 dinner: Bowl needs Blender, which the household doesn't have."
    )

    OwnedEquipment.objects.create(household=home, equipment=blender)
    assert (
        codes(validate_draft(draft(home, dinners(bowl, eaters)), snapshot(home)))
        == ["firm_exclusion"] * 3
    )


def test_member_exclusion_only_where_they_eat(home, eaters, soup, rule):
    me, kid = eaters
    kid.allergens = [{"name": "Fish", "custom": False}]
    kid.save()
    salmon = dish("salmon", rule, ingredients=[ingredient("salmon", ["fish"])])
    meals = [
        (0, "dinner", salmon, [me]),
        (0, "dinner", soup, [kid]),
        (1, "dinner", salmon, eaters),
        (2, "dinner", soup, eaters),
    ]

    errors = validate_draft(draft(home, meals), snapshot(home))

    assert [(e.code, e.target) for e in errors] == [("firm_exclusion", "meal:1:dinner:0")]
    assert "breaks Kid's Fish exclusion" in errors[0].message


def test_custom_exclusion_by_matched_ingredient(home, eaters, soup, rule):
    me, _ = eaters
    me.allergens = [{"name": "Cilantro", "custom": True}]
    me.save()
    salsa = component("salsa", rule, ingredients=[ingredient("cilantro")])
    tacos = dish("tacos", rule, components=[salsa])

    errors = validate_draft(draft(home, dinners(tacos, eaters)), snapshot(home))

    assert codes(errors) == ["firm_exclusion"] * 3


@pytest.mark.parametrize(
    ("name", "entry", "kind", "breaks"),
    [
        ("Peanut sauce", "Peanuts", "allergen", True),
        ("Almond milk", "Tree nuts", "allergen", True),
        ("Coconut milk", "Dairy", "allergen", False),
        ("Dairy-free yogurt", "Dairy", "allergen", False),
        ("Greek yogurt", "Dairy", "allergen", True),
        ("Chicken stock", "Vegetarian", "diet", True),
        ("Vegan cheese", "Vegan", "diet", False),
        ("Fresh cilantro", "Cilantro", "allergen", True),
        ("Eggplant", "Eggs", "allergen", False),
    ],
)
def test_guessed_ingredients_are_checked_by_name(home, eaters, rule, name, entry, kind, breaks):
    """A household-only, unreviewed ingredient (one Callie made up) with no tags."""
    field = "diet" if kind == "diet" else "allergens"
    setattr(home, field, [{"name": entry, "firm": True, "custom": False}])
    home.save()
    made = Ingredient.objects.create(
        owner=home, slug="made", name=name, category="other", unit_dimension="mass"
    )
    new = dish("new", rule, household=home, ingredients=[made])

    errors = validate_draft(draft(home, dinners(new, eaters)), snapshot(home))

    assert codes(errors) == (["firm_exclusion"] * 3 if breaks else [])


def test_reviewed_and_catalog_ingredients_trust_their_tags(home, eaters, rule):
    home.allergens = [{"name": "Peanuts", "custom": False}]
    home.save()
    shared = ingredient("peanut-oil")  # catalog, no tags
    own = Ingredient.objects.create(
        owner=home,
        slug="peanut-sauce",
        name="Peanut sauce",
        category="other",
        unit_dimension="mass",
        reviewed=True,
    )
    bowl = dish("bowl", rule, ingredients=[shared, own])

    assert validate_draft(draft(home, dinners(bowl, eaters)), snapshot(home)) == []


# The repair call


def test_repair_test_prompt_repairs_once_and_ends_ready(home, eaters, soup):
    before = counts()

    run = generate(home, prompt="repair-test")

    assert run.state == RunState.READY, run.error
    assert run.requests == 3  # manifest, new recipes, repair
    assert validate_draft(run.draft, snapshot(home)) == []
    assert run.draft.meals.count() == 3
    # The trial writes were rolled back: one draft, and each new recipe and ingredient once.
    assert PlanTemplate.objects.count() == before[0] + 1
    new_recipes = Recipe.objects.filter(owner=home).values_list("pk", flat=True)
    assert sorted(new_recipes) == sorted(run.draft_meta["recipes"]) and len(new_recipes) == 2
    new_ingredients = Ingredient.objects.filter(owner=home).values_list("pk", flat=True)
    assert sorted(new_ingredients) == sorted(run.draft_meta["ingredients"])


def test_repair_fail_test_prompt_ends_failed_and_writes_nothing(home, eaters, soup):
    before = counts()

    run = generate(home, prompt="repair-fail-test")

    assert run.state == RunState.FAILED
    assert (
        run.error
        == "Callie couldn't fix its plan: Day 3 dinner: Me needs a meal. Nothing was saved."
    )
    assert run.requests == 3
    assert run.draft is None
    assert counts() == before


def _repair_with(monkeypatch, answer):
    """Replace the scripted repair model; `answer(context, prompt)` returns a DraftRepair."""
    prompts = []

    def repair_model(context):
        async def repair(messages, info):
            prompt = messages[-1].parts[-1].content
            prompts.append(prompt)
            output = await sync_to_async(answer)(context, prompt)
            return scripted._respond(info, output)

        return FunctionModel(repair)

    monkeypatch.setattr(scripted, "repair_model", repair_model)
    return prompts


def test_repair_call_runs_outside_any_transaction_and_sees_the_errors(
    home, eaters, soup, monkeypatch
):
    seen = []

    def answer(context, prompt):
        seen.append(connection.in_atomic_block)
        return DraftRepair(manifest=scripted.build_manifest(context))

    prompts = _repair_with(monkeypatch, answer)

    run = generate(home, prompt="repair-test")

    assert run.state == RunState.READY, run.error
    assert seen == [False]
    me = eaters[0]
    assert (
        f'{{"code": "missing_meal", "target": "slot:2:dinner:member:{me.pk}", '
        '"message": "Day 3 dinner: Me needs a meal."}'
    ) in prompts[0]
    assert '"new_recipes": [{"key": "callie-sauce"' in prompts[0]


def test_repair_can_rewrite_a_new_recipe(home, eaters, soup, monkeypatch):
    home.allergens = [{"name": "Peanuts", "custom": False}]
    home.save()

    def bowl(*ingredients):
        return NewRecipe(
            key="bowl",
            title="Bowl",
            yield_amount=4,
            yield_unit="count",
            storage="cooked-leftovers",
            ingredients=[IngredientUse(name=name, amount=50, unit="g") for name in ingredients],
            steps=[StepText(text="Cook.")],
        )

    manifest = PlanManifest(
        cook_days=[0],
        meals=every_dinner(new_recipe="bowl"),
        new_recipes=[RecipeRequest(key="bowl", kind="dish", title="Bowl")],
    )
    use_manifest(monkeypatch, lambda ctx: manifest)
    use_recipes(monkeypatch, lambda ctx, req: bowl("Peanut crunch"))  # no tags guessed
    _repair_with(
        monkeypatch, lambda ctx, prompt: DraftRepair(manifest=manifest, recipes=[bowl("Lentils")])
    )

    run = generate(home)

    assert run.state == RunState.READY, run.error
    lines = Recipe.objects.get(owner=home).versions.get().ingredients.all()
    assert [line.ingredient.name for line in lines] == ["Lentils"]
    assert not Ingredient.objects.filter(name="Peanut crunch").exists()


def test_impossible_requests_are_reported(home, eaters, soup, monkeypatch):
    _repair_with(
        monkeypatch,
        lambda ctx, prompt: DraftRepair(impossible="Every dinner on the list has peanuts."),
    )
    before = counts()

    run = generate(home, prompt="repair-test")

    assert run.state == RunState.FAILED
    assert run.error == (
        "Callie can't make this plan: Every dinner on the list has peanuts. Nothing was saved."
    )
    assert counts() == before


def test_repaired_plan_is_checked_like_the_first(home, eaters, soup, monkeypatch):
    bad = MealPick(day=0, slot="dinner", recipe_id=999_999)
    _repair_with(
        monkeypatch,
        lambda ctx, prompt: DraftRepair(manifest=PlanManifest(cook_days=[0], meals=[bad])),
    )

    run = generate(home, prompt="repair-test")

    assert run.state == RunState.FAILED
    assert "wasn't on its list" in run.error


@override_settings(AI_RUN_REQUEST_LIMIT=2)
def test_repair_counts_toward_the_request_limit(home, eaters, soup):
    before = counts()

    run = generate(home, prompt="repair-test")

    assert run.state == RunState.FAILED
    assert run.error == OVER_LIMIT
    assert run.requests == 2
    assert counts() == before


def test_save_validates_again(home, eaters, soup, monkeypatch):
    """A draft that passed its trial is still checked in the final transaction."""
    calls = []
    check = validation.validate_draft

    def validate(draft_, snapshot_):
        calls.append(draft_.pk)
        if len(calls) == 2:
            return [validation.DraftError("changed", "draft", "Something changed.")]
        return check(draft_, snapshot_)

    monkeypatch.setattr(validation, "validate_draft", validate)
    before = counts()

    run = generate(home)

    assert run.state == RunState.FAILED
    assert "Something changed." in run.error
    assert len(calls) == 2 and run.requests == 2
    assert counts() == before


@pytest.mark.parametrize(
    ("name", "tag"),
    [
        ("Buttermilk", ExclusionTag.MILK),
        ("Parmesan", ExclusionTag.MILK),
        ("Soy sauce", ExclusionTag.WHEAT),
        ("Soy sauce", ExclusionTag.GLUTEN),
        ("Panko breadcrumbs", ExclusionTag.WHEAT),
    ],
)
def test_common_names_count_for_their_tag(name, tag):
    words = validation.TAG_WORDS[tag]
    assert any(validation._has_word(validation._words(name), word) for word in words)
