"""The `sample_plan` fixture (#69): plan inputs only, for Engine and UI tests.

Checks the cases the Engine relies on with plain arithmetic over the rows
(docs/data.md#components, docs/prep.md#storage-guidance), not with Engine code.
"""

import datetime
from decimal import Decimal

import pytest
from django.core.management import call_command

from accounts.models import HouseholdMember
from catalog.models import Ingredient, Recipe, RecipeVersion, StorageRule
from planning.models import (
    CookingBatch,
    MealAllocation,
    MealPlan,
    PlanChange,
    PrepTask,
    ShoppingItem,
)
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db


@pytest.fixture
def sp():
    return sample_plan()


def servings(meal):
    return sum(member.portion_size for member in meal.eaters.all())


def draw_date(meal):
    """Meals draw from the batch on the latest cook date on or before them."""
    return max(day for day in meal.plan.cook_dates if day <= meal.date)


def needs(version, factor=Decimal(1)):
    """Flatten a version into {component or ingredient version: amount} for `factor` batches."""
    out = {}
    for line in version.components.select_related("child"):
        amount = line.amount * factor
        out[line.child] = out.get(line.child, 0) + amount
        for child, child_amount in needs(line.child, amount / line.child.yield_amount).items():
            out[child] = out.get(child, 0) + child_amount
    return out


def rice_needed(meal, rice):
    batches = servings(meal) / meal.recipe_version.yield_amount
    return needs(meal.recipe_version, batches).get(rice, Decimal(0))


def flat_tags(version):
    """Exclusion tags of a version's flattened ingredients, nested components included."""
    groups = version.ingredients.values_list("ingredient__exclusion_tags", flat=True)
    tags = {tag for group in groups for tag in group}
    for line in version.components.select_related("child"):
        tags |= flat_tags(line.child)
    return tags


def past_fridge(meal):
    """Storage rules of the meal's recipe and its components that it outlives in the fridge."""
    gap = (meal.date - draw_date(meal)).days
    versions = [meal.recipe_version, *needs(meal.recipe_version)]
    return [v.storage_rule for v in versions if gap > v.storage_rule.fridge_days]


def test_loads_a_seven_day_plan_with_snacks(sp):
    plan = sp.plan
    assert (plan.start_date, plan.days, plan.end_date.isoformat()) == (
        SAMPLE_SUNDAY,
        7,
        "2026-12-19",
    )
    assert plan.cook_dates == [SAMPLE_SUNDAY, SAMPLE_FRIDAY]
    assert plan.household == sp.household == sp.template.household
    assert plan.meals.count() == sp.template.meals.count() == 13
    assert plan.meals.filter(slot="snack").count() == 3
    assert {m.date for m in plan.meals.filter(slot="dinner")} == {
        SAMPLE_SUNDAY + datetime.timedelta(days=d) for d in range(7)
    }
    for meal in plan.meals.all():
        twin = sp.template.meals.get(
            day=(meal.date - plan.start_date).days, slot=meal.slot, slot_index=meal.slot_index
        )
        assert twin.recipe_version == meal.recipe_version
        assert set(twin.eaters.all()) == set(meal.eaters.all())


def test_no_calculated_rows(sp):
    for model in (CookingBatch, MealAllocation, PrepTask, PlanChange):
        assert not model.objects.exists(), model
    assert not ShoppingItem.objects.filter(household=sp.household).exists()
    assert not sp.plan.meals.filter(is_frozen=True).exists()


def test_self_contained_catalog(sp):
    versions = RecipeVersion.objects.filter(recipe__slug__startswith="sample-")
    assert all(v.sealed for v in versions)
    assert set(sp.versions.values()) == set(versions)
    assert len(sp.versions) == Recipe.objects.count() == 13
    assert not Ingredient.objects.exclude(slug__startswith="sample-").exists()
    assert not StorageRule.objects.exclude(slug__startswith="sample-").exists()
    for version in versions:
        assert version.steps.exists()
        assert version.ingredients.exists() or version.components.exists()


def test_eaters_belong_to_the_household(sp):
    own = set(sp.household.members.all())
    for meal in [*sp.plan.meals.all(), *sp.template.meals.all()]:
        eaters = set(meal.eaters.all())
        assert eaters and eaters <= own


def test_members_have_different_portion_sizes(sp):
    sizes = [m.portion_size for m in sp.members.values()]
    assert sorted(sizes) == [Decimal("0.5"), Decimal(1), Decimal("1.5")]
    assert sp.members["jo"].is_owner


def test_rice_case_600_and_400_make_one_1000_g_batch(sp):
    rice = sp.rice
    users = [m for m in sp.plan.meals.all() if rice_needed(m, rice)]
    assert sorted(users, key=lambda m: m.date) == [sp.meals["rice_600"], sp.meals["rice_400"]]
    assert [rice_needed(m, rice) for m in users] == [Decimal(600), Decimal(400)]
    assert {draw_date(m) for m in users} == {SAMPLE_SUNDAY}
    # Two dishes, so the batch feeds two downstream batches: two allocations.
    assert len({m.recipe_version for m in users}) == 2
    assert sum(rice_needed(m, rice) for m in users) == rice.yield_amount == Decimal(1000)
    raw = rice.ingredients.get()
    assert (raw.ingredient, raw.amount) == (sp.raw_rice, Decimal(330))
    assert not sp.raw_rice.uses.exclude(version=rice).exists()


def test_vegetables_shared_by_three_meals(sp):
    vegetables = sp.versions["roasted-vegetables"]
    users = [m for m in sp.plan.meals.all() if vegetables in needs(m.recipe_version)]
    assert users == [sp.meals["rice_600"], sp.meals["rice_400"], sp.meals["vegetables_third"]]
    assert {draw_date(m) for m in users} == {SAMPLE_SUNDAY}
    sauce = sp.versions["sesame-ginger-sauce"]
    assert len([m for m in sp.plan.meals.all() if sauce in needs(m.recipe_version)]) == 2


def test_storage_cases(sp):
    meals = sp.meals
    late = {m: past_fridge(m) for m in sp.plan.meals.all() if past_fridge(m)}
    assert set(late) == {meals["freezes"], meals["cannot_freeze"], meals["past_freezer"]}
    for meal, rules in late.items():
        assert rules == [meal.recipe_version.storage_rule], meal

    gap = {name: (meals[name].date - draw_date(meals[name])).days for name in meals}
    freezes = meals["freezes"].recipe_version.storage_rule
    assert freezes.can_freeze and gap["freezes"] <= freezes.freezer_days
    assert not meals["cannot_freeze"].recipe_version.storage_rule.can_freeze
    short = meals["past_freezer"].recipe_version.storage_rule
    assert short.can_freeze
    assert gap["past_freezer"] > short.fridge_days + short.freezer_days


def test_sesame_exclusion_held_by_one_eater(sp):
    lily = sp.members["lily"]
    with_allergens = [m for m in HouseholdMember.objects.all() if m.allergens]
    assert with_allergens == [lily]
    assert lily.allergens == [{"name": "Sesame", "custom": False}]
    assert sp.household.allergens == []
    sesame = [m for m in sp.plan.meals.all() if "sesame" in flat_tags(m.recipe_version)]
    assert len(sesame) == 3
    for meal in sesame:
        assert lily not in meal.eaters.all()
    assert any(lily in m.eaters.all() for m in sp.plan.meals.all())


def test_reloads_in_place(sp):
    counts = [m.objects.count() for m in (RecipeVersion, MealPlan, Ingredient)]
    meals = sp.plan.meals.count()
    call_command("loaddata", "sample_plan", verbosity=0)
    assert counts == [m.objects.count() for m in (RecipeVersion, MealPlan, Ingredient)]
    assert sp.plan.meals.count() == meals
    assert RecipeVersion.objects.filter(sealed=False).count() == 0


@pytest.mark.parametrize("order", [("workflow", "sample_plan"), ("sample_plan", "workflow")])
def test_loads_with_workflow_in_either_order(order):
    for name in order:
        call_command("loaddata", name, verbosity=0)
    assert MealPlan.objects.count() == 3
    assert MealPlan.objects.get(pk=7001).meals.count() == 13
    assert MealPlan.objects.get(pk=9001).meals.count() == 3
    assert RecipeVersion.objects.filter(sealed=False).count() == 0
    sample = RecipeVersion.objects.filter(recipe__slug__startswith="sample-")
    assert all(7001 <= pk <= 7999 for pk in sample.values_list("pk", flat=True))
    assert Recipe.objects.count() == 13 + 2
