"""Shopping lines and the household list (#18) on the sample plan (#69)."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounts.models import Household
from catalog.models import Category, Ingredient
from planning.models import Meal, MealPlan, PlanState, ShoppingItem, TemplateMeal
from planning.services.batches import PlanValidationError, rebuild_batches
from planning.services.shopping import (
    ShoppingError,
    add_custom_item,
    clear_bought,
    grocery_estimate,
    household_shopping,
    rebuild_shopping,
    set_item_checked,
    set_user_amount,
)
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
MONDAY = SAMPLE_SUNDAY + DAY
WEDNESDAY = SAMPLE_SUNDAY + 3 * DAY
RAW_PER_COOKED = Decimal("0.33")  # steamed rice: 330 g raw rice per 1,000 g batch


@pytest.fixture
def sp():
    return sample_plan()


def rebuild(*plans):
    for plan in plans:
        rebuild_batches(plan)
        rebuild_shopping(plan)


def add_meal(plan, version, date, slot, eaters):
    meal = Meal.objects.create(plan=plan, recipe_version=version, date=date, slot=slot)
    meal.eaters.set(eaters)
    return meal


def place(template, start):
    """Place a saved plan as a dated plan starting on `start`, like Calendar placement."""
    plan = MealPlan.objects.create(
        household=template.household,
        source_template=template,
        name=template.name,
        start_date=start,
        days=template.days,
        cook_dates=[start + day * DAY for day in template.cook_days],
    )
    for meal in template.meals.all():
        add_meal(plan, meal.recipe_version, start + meal.day * DAY, meal.slot, meal.eaters.all())
    return plan


def line_for(shopping, ingredient):
    matches = [line for line in shopping.lines if line.ingredient == ingredient]
    assert len(matches) == 1, matches
    return matches[0]


def items(plan):
    return {
        (i.cook_date, i.ingredient.slug): i
        for i in plan.shopping_items.select_related("ingredient")
    }


# Calculation


def test_each_batch_expands_once_and_raw_rice_is_counted_once(sp):
    rebuild(sp.plan)
    rice = items(sp.plan)
    # The 1,000 g rice batch feeds two bowls; its 330 g of raw rice is counted once, and the
    # bowls themselves add none (their rice comes from the batch).
    assert rice[(SAMPLE_SUNDAY, "sample-white-rice")].amount == Decimal("330.000")
    assert (SAMPLE_FRIDAY, "sample-white-rice") not in rice


def test_lines_have_one_unit_dimension_and_decimal_amounts(sp):
    rebuild(sp.plan)
    rows = list(sp.plan.shopping_items.select_related("ingredient"))
    assert rows
    for row in rows:
        assert row.unit_dimension == row.ingredient.unit_dimension
        assert row.category == row.ingredient.category
        assert isinstance(row.amount, Decimal) and row.amount > 0
        assert row.cook_date in sp.plan.cook_dates
    keys = [(r.cook_date, r.ingredient_id, r.unit_dimension) for r in rows]
    assert len(keys) == len(set(keys))


def test_non_shoppable_ingredients_are_left_out(sp):
    rebuild(sp.plan)
    soy = Ingredient.objects.get(slug="sample-soy-sauce")
    assert sp.plan.shopping_items.filter(ingredient=soy).exists()
    Ingredient.objects.filter(pk=soy.pk).update(shoppable=False)  # like water
    rebuild_shopping(sp.plan)
    assert not sp.plan.shopping_items.filter(ingredient=soy).exists()


def test_tab_groups_lines_by_category_in_catalog_order(sp):
    rebuild(sp.plan)
    shopping = household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY)
    categories = [category for category, _ in shopping.groups]
    order = list(Category.values)
    assert categories == sorted(categories, key=order.index)
    for category, lines in shopping.groups:
        assert lines and all(line.category == category for line in lines)
    # A Sunday tab shows only Sunday's batches.
    assert {i.cook_date for line in shopping.lines for i in line.items} == {SAMPLE_SUNDAY}


def test_grocery_estimate_equals_rebuild_of_the_plan_placed_once(sp):
    estimate = grocery_estimate(sp.template)
    rebuild_batches(sp.plan)
    saved = rebuild_shopping(sp.plan)
    assert estimate
    assert [(line.cook_day, line.ingredient.pk, line.amount) for line in estimate] == [
        ((row.cook_date - sp.plan.start_date).days, row.ingredient_id, row.amount) for row in saved
    ]
    assert not ShoppingItem.objects.filter(plan__isnull=True).exists()


def test_rebuild_refuses_a_plan_with_errors(sp):
    rebuild(sp.plan)
    before = sp.plan.shopping_items.count()
    sp.meals["rice_600"].eaters.clear()
    with pytest.raises(PlanValidationError):
        rebuild_shopping(sp.plan)
    assert sp.plan.shopping_items.count() == before


# Scenario 7 and the cook-day example (docs/shopping.md#checks-edits-and-recalculation)


def test_sunday_rice_edits_leave_wednesday_rice_alone_across_rebuilds(sp):
    jo, max_ = sp.members["jo"], sp.members["max"]
    bowl = sp.versions["chicken-rice-bowl"]
    # Rice on a second cook day of the same plan: a Wednesday bowl for Jo and Max.
    sp.plan.cook_dates = [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]
    sp.plan.save()
    add_meal(sp.plan, bowl, WEDNESDAY, "lunch", [jo, max_])
    # A second, overlapping plan needs rice on Sunday too: one bowl for Jo.
    other = MealPlan.objects.create(
        household=sp.household, start_date=SAMPLE_SUNDAY, days=1, cook_dates=[SAMPLE_SUNDAY]
    )
    add_meal(other, bowl, SAMPLE_SUNDAY, "lunch", [jo])
    rebuild(sp.plan, other)

    sunday = line_for(household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY), sp.raw_rice)
    # 1,000 g cooked from the sample plan, 200 g (1/2 x 400) from the other: one merged line.
    assert sunday.amount == Decimal("330") + 200 * RAW_PER_COOKED
    assert {item.plan_id for item in sunday.items} == {sp.plan.pk, other.pk}

    set_user_amount(sp.household, sunday.item_ids, Decimal(300))
    set_item_checked(sp.household, sunday.item_ids, True)

    def wednesday():
        return line_for(household_shopping(sp.household, MONDAY, WEDNESDAY), sp.raw_rice)

    def sunday_line():
        return line_for(household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY), sp.raw_rice)

    def check_both_tabs():
        line = sunday_line()
        assert line.checked
        assert line.quantity == line.user_amount == Decimal(300)
        # 300 split by 330 : 66, as 250 and 50.
        assert {item.plan_id: item.user_amount for item in line.items} == {
            sp.plan.pk: Decimal(250),
            other.pk: Decimal(50),
        }
        wed = wednesday()
        assert [item.plan_id for item in wed.items] == [sp.plan.pk]
        assert not wed.checked
        assert wed.user_amount is None
        assert wed.quantity == 500 * RAW_PER_COOKED  # 2.5/2 x 400 g cooked

    check_both_tabs()
    rebuild(sp.plan, other)  # a rebuild, then a fresh read as after signing back in
    check_both_tabs()

    # And the other way round: checking Wednesday leaves Sunday's edit as it was.
    set_item_checked(sp.household, wednesday().item_ids, True)
    assert wednesday().checked
    assert sunday_line().quantity == Decimal(300)


def test_lines_merge_only_within_one_cook_date(sp):
    bowl = sp.versions["chicken-rice-bowl"]
    sp.plan.cook_dates = [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]
    sp.plan.save()
    add_meal(sp.plan, bowl, WEDNESDAY, "lunch", [sp.members["jo"]])
    rebuild(sp.plan)
    # A range that spans two cook dates keeps one rice line per date.
    shopping = household_shopping(sp.household, SAMPLE_SUNDAY, WEDNESDAY)
    rice = [line for line in shopping.lines if line.ingredient == sp.raw_rice]
    assert sorted({item.cook_date for item in line.items}.pop() for line in rice) == [
        SAMPLE_SUNDAY,
        WEDNESDAY,
    ]


def test_checks_and_edits_stay_on_lines_that_still_exist(sp):
    rebuild(sp.plan)
    rice = items(sp.plan)[(SAMPLE_SUNDAY, "sample-white-rice")]
    set_user_amount(sp.household, [rice.pk], 500)
    set_item_checked(sp.household, [rice.pk], True)

    sp.meals["rice_400"].delete()  # the rice batch shrinks to 600 g
    rebuild(sp.plan)
    rice.refresh_from_db()
    assert rice.amount == 600 * RAW_PER_COOKED
    assert rice.checked and rice.user_amount == Decimal(500)


def test_a_line_whose_ingredient_is_gone_is_removed_even_if_checked(sp):
    rebuild(sp.plan)
    tuna = items(sp.plan)[(SAMPLE_SUNDAY, "sample-tuna")]
    set_item_checked(sp.household, [tuna.pk], True)
    Meal.objects.filter(plan=sp.plan, recipe_version=sp.versions["tuna-pasta-salad"]).delete()
    rebuild(sp.plan)
    assert not ShoppingItem.objects.filter(pk=tuna.pk).exists()


# Merged lines


def test_edit_on_one_plan_sets_just_that_line_and_none_clears_it(sp):
    rebuild(sp.plan)
    line = line_for(household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY), sp.raw_rice)
    (row,) = set_user_amount(sp.household, line.item_ids, "412.5")
    assert row.user_amount == Decimal("412.500")
    set_user_amount(sp.household, line.item_ids, None)
    row.refresh_from_db()
    assert row.user_amount is None


@pytest.mark.parametrize("amount", [0, -1, "abc", "NaN"])
def test_edit_needs_a_positive_amount(sp, amount):
    rebuild(sp.plan)
    rice = items(sp.plan)[(SAMPLE_SUNDAY, "sample-white-rice")]
    with pytest.raises(ShoppingError):
        set_user_amount(sp.household, [rice.pk], amount)
    rice.refresh_from_db()
    assert rice.user_amount is None


def test_two_placements_keep_independent_lines(sp):
    later = place(sp.template, SAMPLE_SUNDAY + 7 * DAY)
    rebuild(sp.plan, later)
    first = line_for(household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY), sp.raw_rice)
    second = line_for(
        household_shopping(sp.household, SAMPLE_SUNDAY + 7 * DAY, SAMPLE_SUNDAY + 7 * DAY),
        sp.raw_rice,
    )
    assert [i.plan_id for i in first.items] == [sp.plan.pk]
    assert [i.plan_id for i in second.items] == [later.pk]
    set_item_checked(sp.household, first.item_ids, True)
    assert not ShoppingItem.objects.get(pk=second.item_ids[0]).checked
    assert items(sp.plan).keys() == {(date - 7 * DAY, slug) for date, slug in items(later).keys()}


def test_removing_a_dated_plan_removes_its_lines(sp):
    later = place(sp.template, SAMPLE_SUNDAY + 7 * DAY)
    rebuild(sp.plan, later)
    week = (SAMPLE_SUNDAY, SAMPLE_SUNDAY + 13 * DAY)

    MealPlan.objects.filter(pk=later.pk).update(state=PlanState.REMOVED)
    plans = {
        i.plan_id for line in household_shopping(sp.household, *week).lines for i in line.items
    }
    assert plans == {sp.plan.pk}
    rebuild_shopping(later)
    assert not later.shopping_items.exists()

    sp.plan.delete()
    assert not ShoppingItem.objects.filter(household=sp.household).exists()


# Household items


def test_custom_items_belong_to_the_household_until_cleared(sp):
    rebuild(sp.plan)
    towels = add_custom_item(sp.household, "  Paper towels ")
    soap = add_custom_item(sp.household, "Dish soap", amount=2)
    assert towels.plan is None and towels.name == "Paper towels"
    assert soap.user_amount == Decimal(2)

    default_tab = household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY)
    assert set(default_tab.custom) == {towels, soap}
    later_tab = household_shopping(sp.household, MONDAY, SAMPLE_FRIDAY, with_custom=False)
    assert later_tab.custom == ()

    rice = line_for(default_tab, sp.raw_rice)
    set_item_checked(sp.household, [towels.pk], True)
    set_item_checked(sp.household, rice.item_ids, True)
    rebuild(sp.plan)  # household items survive rebuilds
    assert household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY).custom == (towels, soap)

    assert clear_bought(sp.household) == 1  # towels; the checked rice line stays with its plan
    assert household_shopping(sp.household, SAMPLE_SUNDAY, SAMPLE_SUNDAY).custom == (soap,)
    assert ShoppingItem.objects.get(pk=rice.item_ids[0]).checked


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
def test_custom_item_needs_a_short_name(sp, name):
    with pytest.raises(ShoppingError):
        add_custom_item(sp.household, name)


def test_custom_item_is_edited_on_its_own(sp):
    rebuild(sp.plan)
    towels = add_custom_item(sp.household, "Paper towels")
    rice = items(sp.plan)[(SAMPLE_SUNDAY, "sample-white-rice")]
    with pytest.raises(ShoppingError):
        set_user_amount(sp.household, [towels.pk, rice.pk], 3)
    set_user_amount(sp.household, [towels.pk], 3)
    towels.refresh_from_db()
    assert towels.user_amount == Decimal(3)


# Ownership and query counts


def test_another_household_changes_and_sees_nothing(sp):
    rebuild(sp.plan)
    owner = get_user_model().objects.create_user(username="other", email="other@example.com")
    stranger = Household.objects.create(owner=owner, name="Other")
    rice = items(sp.plan)[(SAMPLE_SUNDAY, "sample-white-rice")]
    towels = add_custom_item(sp.household, "Paper towels")
    for ids in ([rice.pk], [rice.pk, towels.pk], []):
        with pytest.raises(ShoppingItem.DoesNotExist):
            set_item_checked(stranger, ids, True)
        with pytest.raises(ShoppingItem.DoesNotExist):
            set_user_amount(stranger, ids, 1)
    assert clear_bought(stranger) == 0
    rice.refresh_from_db()
    assert not rice.checked and rice.user_amount is None
    assert household_shopping(stranger, SAMPLE_SUNDAY, SAMPLE_FRIDAY).lines == []
    assert household_shopping(stranger, SAMPLE_SUNDAY, SAMPLE_FRIDAY).custom == ()


def queries(func, *args, **kwargs):
    with CaptureQueriesContext(connection) as ctx:
        func(*args, **kwargs)
    return len(ctx.captured_queries)


def test_query_counts_do_not_grow_with_the_plan(sp):
    rebuild(sp.plan)
    small = (queries(rebuild_shopping, sp.plan), queries(grocery_estimate, sp.template))
    tab = queries(household_shopping, sp.household, SAMPLE_SUNDAY, SAMPLE_FRIDAY)
    assert tab == 1

    # Double every meal in the plan and its saved plan.
    for meal in list(sp.template.meals.all()):
        eaters = list(meal.eaters.all())
        add_meal(sp.plan, meal.recipe_version, SAMPLE_SUNDAY + meal.day * DAY, meal.slot, eaters)
        copy = TemplateMeal.objects.create(
            template=sp.template,
            recipe_version=meal.recipe_version,
            day=meal.day,
            slot=meal.slot,
            slot_index=1,
        )
        copy.eaters.set(eaters)
    rebuild(sp.plan)
    large = (queries(rebuild_shopping, sp.plan), queries(grocery_estimate, sp.template))
    assert large == small
