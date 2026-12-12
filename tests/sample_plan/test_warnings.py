"""Diet, food-safety, and equipment warnings (#55) on the sample plan (#69)."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounts.models import Household, HouseholdMember
from catalog.models import Equipment, OwnedEquipment, Recipe, RecipeVersion, hash_content
from planning.models import Meal, TemplateMeal
from planning.services.batches import PlanView, ViewMeal
from planning.services.prep import rebuild_prep
from planning.services.warnings import (
    ADD_COOK_DAY,
    ASK_CALLIE,
    DIET,
    EDIT_EQUIPMENT,
    EDIT_MEAL,
    EQUIPMENT,
    FRIDGE_LIFE,
    firm_tags,
    plan_warnings,
    tags_for,
)
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

MONDAY = SAMPLE_SUNDAY + datetime.timedelta(days=1)
TUESDAY = SAMPLE_SUNDAY + datetime.timedelta(days=2)


@pytest.fixture
def sp():
    return sample_plan()


def kinds(warnings):
    return [(w.kind, w.target_id) for w in warnings]


def of_kind(warnings, kind):
    return [w for w in warnings if w.kind == kind]


def test_sample_plan_warns_only_about_fridge_life(sp):
    warnings = plan_warnings(sp.plan)
    # Lily's sesame allergy clashes with nothing: she isn't an eater on either sesame meal.
    assert kinds(warnings) == [
        (FRIDGE_LIFE, sp.meals["past_freezer"].pk),
        (FRIDGE_LIFE, sp.meals["cannot_freeze"].pk),
    ]


def test_cannot_freeze_offers_add_a_cook_day(sp):
    [_, salad] = plan_warnings(sp.plan)
    assert salad.message == (
        "Thu Dec 17 lunch: Tuna pasta salad is eaten 4 days after it's cooked, but it keeps "
        "3 days in the fridge and can't be frozen."
    )
    [fix] = salad.fixes
    # Monday is the earliest cook day that keeps Thursday's salad inside 3 fridge days.
    assert (fix.code, fix.label, fix.day) == (ADD_COOK_DAY, "Add a cook day", MONDAY)


def test_frozen_meals_use_freezer_days(sp):
    soup, _ = plan_warnings(sp.plan)
    assert soup.message == (
        "Wed Dec 16 dinner: Red lentil soup is eaten 3 days after it's cooked. It's frozen, but "
        "it keeps 1 day in the freezer."
    )
    assert [(f.code, f.day) for f in soup.fixes] == [(ADD_COOK_DAY, TUESDAY)]
    # Sesame chicken is frozen too, inside its freezer days, so it has no warning.
    assert sp.meals["freezes"].pk not in {w.target_id for w in plan_warnings(sp.plan)}


def test_adding_the_suggested_cook_day_clears_the_warning(sp):
    sp.plan.cook_dates = [SAMPLE_SUNDAY, MONDAY, TUESDAY, sp.friday]
    sp.plan.save(update_fields=["cook_dates"])
    assert plan_warnings(sp.plan) == []


def test_firm_allergy_checks_the_meals_eaters_on_flattened_ingredients(sp):
    lily = sp.members["lily"]
    bowl = sp.meals["rice_400"]  # sesame tofu bowl: sesame only through its sauce component
    assert not bowl.recipe_version.ingredients.filter(
        ingredient__exclusion_tags__contains=["sesame"]
    ).exists()
    bowl.eaters.add(lily)
    [warning] = of_kind(plan_warnings(sp.plan), DIET)
    assert warning.target_id == bowl.pk
    assert warning.message == (
        "Mon Dec 14 lunch: Sesame tofu rice bowl has sesame, which Lily can't have."
    )
    assert [(f.code, f.label) for f in warning.fixes] == [
        (EDIT_MEAL, "Edit meal"),
        (ASK_CALLIE, "Ask Callie"),
    ]


def test_diet_changes_later_show_on_planned_meals(sp):
    max_ = sp.members["max"]
    max_.diet = [{"name": "Vegetarian", "firm": True, "custom": False}]
    max_.save(update_fields=["diet"])
    flagged = {w.target_id for w in of_kind(plan_warnings(sp.plan), DIET)}
    # Chicken bowl, tuna salad, sesame chicken, and both turkey chili dinners.
    assert flagged == set(
        Meal.objects.filter(
            plan=sp.plan, recipe_version__title__regex="Chicken|chicken|Tuna|Turkey"
        ).values_list("pk", flat=True)
    )
    assert len(flagged) == 5


def test_preferences_and_unknown_names_dont_warn(sp):
    jo = sp.members["jo"]
    jo.diet = [{"name": "Vegetarian", "firm": False, "custom": False}]
    jo.allergens = [{"name": "Nightshades", "custom": True}]
    jo.save(update_fields=["diet", "allergens"])
    assert of_kind(plan_warnings(sp.plan), DIET) == []


def test_household_exclusions_apply_to_every_meal(sp):
    sp.household.allergens = [{"name": "Milk", "custom": False}]
    sp.household.save(update_fields=["allergens"])
    lily = sp.members["lily"]
    lily.allergens = [{"name": "Sesame", "custom": False}, {"name": "Milk", "custom": False}]
    lily.save(update_fields=["allergens"])
    diet = of_kind(plan_warnings(sp.plan), DIET)
    assert diet[0].message == (
        "Mon Dec 14 dinner: Black bean quesadillas has milk, which your household can't have."
    )
    # Two quesadillas, pasta, two parfaits on Wednesday and Friday.
    assert len(diet) == 5


def test_several_people_with_different_clashes(sp):
    bowl = sp.meals["rice_400"]
    bowl.eaters.add(sp.members["lily"])
    max_ = sp.members["max"]
    max_.allergens = [{"name": "Soy", "custom": False}]
    max_.save(update_fields=["allergens"])
    # Sesame chicken has soy too, through the same sauce.
    warning, chicken = of_kind(plan_warnings(sp.plan), DIET)
    assert chicken.target_id == sp.meals["freezes"].pk
    assert warning.message == (
        "Mon Dec 14 lunch: Sesame tofu rice bowl has sesame and soy. "
        "Max can't have soy; Lily can't have sesame."
    )


def test_name_mapping():
    assert tags_for("Tree nuts") == {"tree-nut"}
    assert tags_for("peanut") == tags_for("Peanuts") == {"peanut"}
    assert tags_for("Gluten-free") == {"gluten", "wheat"}
    assert "animal-product" in tags_for("Vegan")
    assert tags_for("Crustacean shellfish") == {"crustacean-shellfish"}
    assert tags_for("Low-carb") == tags_for("Nightshades") == frozenset()
    assert firm_tags(
        [{"name": "Vegan", "firm": False}, {"name": "Pescatarian", "firm": True}],
        [{"name": "Sesame"}],
    ) == {"meat", "pork", "beef", "poultry", "sesame"}
    assert firm_tags(None, None) == frozenset()


def test_another_households_eater_is_never_named(sp):
    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    other = Household.objects.create(owner=stranger, name="Other")
    outsider = HouseholdMember.objects.create(
        household=other, name="Outsider", allergens=[{"name": "Sesame", "custom": False}]
    )
    sp.meals["rice_400"].eaters.add(outsider)
    messages = " ".join(w.message for w in plan_warnings(sp.plan))
    assert "Outsider" not in messages
    assert of_kind(plan_warnings(sp.plan), DIET) == []


def _version_with(sp, slug, *, household=None, equipment=()):
    recipe = Recipe.objects.create(
        slug=slug, kind="dish", provenance_source="original", owner=household
    )
    version = RecipeVersion.objects.create(
        recipe=recipe,
        household=household,
        number=1,
        title=f"Secret {slug}",
        yield_amount=Decimal(4),
        yield_unit="serving",
        storage_rule=sp.versions["turkey-chili"].storage_rule,
        content_hash=hash_content(slug),
    )
    version.equipment.add(*equipment)
    version.seal()
    return version


def test_another_households_recipe_is_never_named(sp):
    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    other = Household.objects.create(owner=stranger, name="Other")
    secret = _version_with(sp, "theirs", household=other)
    Meal.objects.filter(pk=sp.meals["rice_400"].pk).update(recipe_version=secret)
    warnings = plan_warnings(sp.plan)
    assert "Secret" not in " ".join(w.message for w in warnings)
    assert sp.meals["rice_400"].pk not in {w.target_id for w in warnings}


def test_equipment_the_household_doesnt_have(sp):
    blender = Equipment.objects.create(slug="blender", name="Blender")
    pot = Equipment.objects.create(slug="stock-pot", name="Stock pot")
    soup = _version_with(sp, "blended-soup", equipment=[blender, pot])
    meal = sp.meals["rice_600"]
    Meal.objects.filter(pk=meal.pk).update(recipe_version=soup)
    OwnedEquipment.objects.create(household=sp.household, equipment=pot)
    [warning] = of_kind(plan_warnings(sp.plan), EQUIPMENT)
    assert warning.target_id == meal.pk
    assert warning.missing_equipment == (blender,)
    assert warning.message == (
        "Sun Dec 13 dinner: Secret blended-soup needs equipment you don't have: Blender."
    )
    assert [f.code for f in warning.fixes] == [EDIT_MEAL, EDIT_EQUIPMENT]
    OwnedEquipment.objects.create(household=sp.household, equipment=blender)
    assert of_kind(plan_warnings(sp.plan), EQUIPMENT) == []


def test_equipment_under_a_component_counts(sp):
    cooker = Equipment.objects.create(slug="rice-cooker", name="Rice cooker")
    rice = sp.rice
    RecipeVersion.equipment.through.objects.create(recipeversion=rice, equipment=cooker)
    flagged = {w.target_id for w in of_kind(plan_warnings(sp.plan), EQUIPMENT)}
    # The chicken bowl and the tofu bowl both use the rice component.
    assert flagged == {sp.meals["rice_600"].pk, sp.meals["rice_400"].pk}


def test_saved_plan_and_draft_use_relative_days(sp):
    meal = TemplateMeal.objects.get(template=sp.template, day=1, slot="lunch")
    meal.eaters.add(sp.members["lily"])
    for is_draft in (False, True):
        sp.template.is_draft = is_draft
        sp.template.save(update_fields=["is_draft"])
        warnings = plan_warnings(sp.template)
        assert [w.kind for w in warnings] == [DIET, FRIDGE_LIFE, FRIDGE_LIFE]
        diet, soup, salad = warnings
        assert diet.target_id == meal.pk
        assert diet.message.startswith("Day 2 lunch: Sesame tofu rice bowl has sesame")
        assert soup.message.startswith("Day 4 dinner: Red lentil soup")
        assert [f.day for f in salad.fixes] == [1]


def test_unsaved_view_meals_have_no_target_id(sp):
    view = PlanView.of(sp.template)
    salad = next(m for m in view.meals if m.recipe_version == sp.versions["tuna-pasta-salad"])
    unsaved = ViewMeal(salad.recipe_version, salad.day, salad.slot, salad.eaters)
    view = PlanView(view.household_id, view.cook_days, (*view.meals, unsaved))
    [warning] = [w for w in plan_warnings(view) if w.meal is unsaved]
    assert (warning.kind, warning.target_id) == (FRIDGE_LIFE, None)


def test_warnings_change_nothing(sp):
    rebuild_prep(sp.plan)
    sp.meals["rice_400"].eaters.add(sp.members["lily"])
    before = list(Meal.objects.values())
    with CaptureQueriesContext(connection) as queries:
        plan_warnings(sp.plan)
        plan_warnings(sp.template)
    assert all(q["sql"].lstrip().upper().startswith("SELECT") for q in queries.captured_queries)
    assert list(Meal.objects.values()) == before


def test_query_counts_stay_bounded(sp, django_assert_max_num_queries):
    sp.meals["rice_400"].eaters.add(sp.members["lily"])
    # View, the graph twice (batches and tags), household, equipment, owned, storage rules.
    with django_assert_max_num_queries(15):
        plan_warnings(sp.plan)
    with django_assert_max_num_queries(15):
        plan_warnings(sp.template)
