"""Sample plan end to end (#56): every step 2 service on one placed week.

Acceptance scenario 4 (docs/acceptance.md#scenarios) and the rice example
(docs/data.md#components): place the saved sample plan, then check batches, prep order,
shopping, warnings, an edit, and Undo on the placed copy.
"""

import datetime
from decimal import Decimal

import pytest

from planning.models import ChangeSource, PrepKind, PrepTask, ShoppingItem
from planning.services.edits import Actor, ChangeEaters, apply_edit, snapshot, undo
from planning.services.placement import apply_placement, preview_placement
from planning.services.prep import rebuild_prep, set_prep_check
from planning.services.quantities import METRIC, US
from planning.services.shopping import (
    household_shopping,
    rebuild_shopping,
    set_item_checked,
    set_user_amount,
)
from planning.services.warnings import ADD_COOK_DAY, FRIDGE_LIFE, plan_warnings
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
START = SAMPLE_SUNDAY + 7 * DAY  # the week after the fixture's own dated plan
FRIDAY = START + 5 * DAY
RICE_PER_SERVING = Decimal(200)  # chicken rice bowl: 600 g of rice for 3 servings


def batch_amounts(plan):
    return sorted(plan.batches.values_list("recipe_version", "cook_date", "amount"))


def item_amounts(plan):
    return sorted(plan.shopping_items.values_list("cook_date", "ingredient", "amount"))


def servings(meal):
    return sum(eater.portion_size for eater in meal.eaters.all())


def test_sample_plan_end_to_end():
    sp = sample_plan()
    jo, max_, lily = sp.members["jo"], sp.members["max"], sp.members["lily"]
    me = Actor(sp.household.owner, ChangeSource.MANUAL)

    # Place the saved plan on an empty week.
    preview = preview_placement(sp.household, sp.template, START)
    assert preview.clashes == ()
    plan = apply_placement(preview, {}, me)
    assert plan.cook_dates == [START, FRIDAY]
    assert plan.meals.count() == sp.template.meals.count() == 13

    def placed(name):
        """The placed copy of one of the fixture's named meals."""
        meal = sp.meals[name]
        return plan.meals.get(date=START + (meal.date - SAMPLE_SUNDAY), slot=meal.slot)

    bowl, tofu_bowl = placed("rice_600"), placed("rice_400")

    # Batches: one 1,000 g rice batch on Sunday feeds both bowls.
    rice = plan.batches.get(recipe_version=sp.rice)
    assert (rice.cook_date, rice.amount) == (START, Decimal(1000))
    assert sorted(rice.allocations.values_list("consumer_batch__recipe_version", "amount")) == [
        (bowl.recipe_version_id, Decimal(600)),
        (tofu_bowl.recipe_version_id, Decimal(400)),
    ]

    # Servings follow eaters and portion sizes: Jo 1 + Max 1.5 + Lily 0.5, and Jo + Max.
    assert set(bowl.eaters.all()) == {jo, max_, lily}
    assert set(tofu_bowl.eaters.all()) == {jo, max_}
    for meal in (bowl, tofu_bowl):
        [allocation] = meal.allocations.all()
        assert allocation.amount == servings(meal)
    assert [servings(bowl), servings(tofu_bowl)] == [Decimal(3), Decimal("2.5")]

    # Prep: the shared rice is cooked once, before either bowl.
    days = rebuild_prep(plan)  # same rows as placement made; returns the ordered days
    sunday = [item.batch.recipe_version for item in days[START].tasks if item.kind == PrepKind.STEP]
    assert sunday.count(sp.rice) == sp.rice.steps.count()
    last_rice = max(i for i, version in enumerate(sunday) if version == sp.rice)
    first_bowl = min(sunday.index(bowl.recipe_version), sunday.index(tofu_bowl.recipe_version))
    assert last_rice < first_bowl

    # Shopping: raw rice is counted once, for the batch (330 g per 1,000 g cooked).
    assert plan.shopping_items.filter(ingredient=sp.raw_rice).count() == 1
    shopping = household_shopping(sp.household, START, START)
    [raw_rice] = [line for line in shopping.lines if line.ingredient == sp.raw_rice]
    assert raw_rice.amount == Decimal(330)

    # Switching to US units changes display only.
    stored = batch_amounts(plan), item_amounts(plan)
    metric = [line.format(METRIC) for line in shopping.lines]
    sp.household.units = US
    sp.household.save(update_fields=["units"])
    rebuild_prep(plan)
    rebuild_shopping(plan)
    shopping = household_shopping(sp.household, START, START)
    us = [line.format(US) for line in shopping.lines]
    assert (batch_amounts(plan), item_amounts(plan)) == stored
    assert raw_rice.format(METRIC) == "330 g" and raw_rice.format(US) == "12 oz"
    assert us != metric and len(us) == len(metric)

    # A meal past fridge life is frozen with a thaw step the day before.
    freezes, past_freezer = placed("freezes"), placed("past_freezer")
    assert freezes.recipe_version.storage_rule.can_freeze
    assert set(plan.meals.filter(is_frozen=True)) == {freezes, past_freezer}
    [thaw] = PrepTask.objects.filter(kind=PrepKind.THAW, meal=freezes)
    assert thaw in [item.task for item in days[freezes.date - DAY].tasks]

    # One unfreezable meal warns, offering a cook day; the frozen meal in time doesn't warn.
    cannot_freeze = placed("cannot_freeze")
    assert not cannot_freeze.recipe_version.storage_rule.can_freeze
    assert not cannot_freeze.is_frozen
    warnings = plan_warnings(plan)
    assert [(w.kind, w.target_id) for w in warnings] == [
        (FRIDGE_LIFE, past_freezer.pk),
        (FRIDGE_LIFE, cannot_freeze.pk),
    ]
    assert [(w.kind, w.meal.day) for w in preview.warnings] == [
        (FRIDGE_LIFE, past_freezer.date),
        (FRIDGE_LIFE, cannot_freeze.date),
    ]
    assert [fix.code for fix in warnings[1].fixes] == [ADD_COOK_DAY]

    # Check a rice step and the raw rice line, and edit its amount.
    rinse = PrepTask.objects.get(batch=rice, step__key="rinse")
    set_prep_check(rinse, True, me)
    set_item_checked(sp.household, raw_rice.item_ids, True)
    set_user_amount(sp.household, raw_rice.item_ids, 500)

    # Edit: Lily stops eating the chicken bowl, so its rice drops by her half serving.
    meals_before = snapshot(plan)
    apply_edit(plan, ChangeEaters(bowl, (jo, max_)), plan.revision, me)
    rice.refresh_from_db()
    assert rice.amount == Decimal(1000) - Decimal("0.5") * RICE_PER_SERVING
    assert plan.shopping_items.get(ingredient=sp.raw_rice).amount == Decimal(297)

    # Undo restores the meals and amounts, and the checks and edits stay.
    undo(plan, plan.revision, me)
    assert snapshot(plan) == meals_before
    assert set(plan.meals.get(pk=bowl.pk).eaters.all()) == {jo, max_, lily}
    assert (batch_amounts(plan), item_amounts(plan)) == stored
    rinse.refresh_from_db()
    assert rinse.checked
    line = ShoppingItem.objects.get(pk__in=raw_rice.item_ids)
    assert line.checked and line.user_amount == Decimal(500)
    assert not plan.changes.exists()
