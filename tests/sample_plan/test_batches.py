"""Servings, batches, and allocations (#16) on the sample plan (#69)."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model

from accounts.models import Household, HouseholdMember
from catalog.models import Recipe, RecipeComponent, RecipeVersion, hash_content
from planning.models import CookingBatch, Meal, MealAllocation, PrepKind, PrepTask
from planning.services.batches import (
    FOREIGN_EATER,
    FOREIGN_VERSION,
    NO_COOK_DAY,
    NO_SERVING_AMOUNT,
    NO_SERVINGS,
    UNSEALED_VERSION,
    PlanValidationError,
    PlanView,
    ViewMeal,
    compute_batches,
    rebuild_batches,
)
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

MONDAY = SAMPLE_SUNDAY + datetime.timedelta(days=1)


@pytest.fixture
def sp():
    return sample_plan()


def amounts(batches, day_of=lambda b: b.cook_day):
    """{(recipe slug without `sample-`, cook day): amount} for computed or saved batches."""
    return {
        (b.recipe_version.recipe.slug.removeprefix("sample-"), day_of(b)): b.amount for b in batches
    }


SUNDAY_AMOUNTS = {
    # Dishes and snacks in servings: Jo 1 + Max 1.5 + Lily 0.5 = 3, Jo and Max = 2.5.
    "chicken-rice-bowl": Decimal(3),
    "sesame-tofu-rice-bowl": Decimal("2.5"),
    "black-bean-quesadillas": Decimal(6),
    "hummus-carrot-sticks": Decimal("2.5"),
    "roasted-vegetable-pasta": Decimal(3),
    "red-lentil-soup": Decimal(3),
    "yogurt-parfait": Decimal(3),
    "tuna-pasta-salad": Decimal(3),
    "sesame-chicken-green-beans": Decimal("2.5"),
    # Components in their yield unit, scaled by servings / dish yield.
    "steamed-rice": Decimal(1000),  # 3/2 x 400 + 2.5/2 x 320
    "roasted-vegetables": Decimal(1000),  # 3/2 x 300 + 2.5/2 x 200 + 3/4 x 400
    "sesame-ginger-sauce": Decimal(150),  # 2.5/2 x 60 + 2.5/2 x 60
}
FRIDAY_AMOUNTS = {"turkey-chili": Decimal(6), "yogurt-parfait": Decimal(3)}


def expected(sunday, friday):
    return {
        **{(slug, sunday): amount for slug, amount in SUNDAY_AMOUNTS.items()},
        **{(slug, friday): amount for slug, amount in FRIDAY_AMOUNTS.items()},
    }


def codes(errors):
    return [error.code for error in errors]


def test_rice_600_and_400_make_one_1000_g_batch_with_two_allocations(sp):
    rebuild_batches(sp.plan)
    rice = sp.rice_batch()
    assert rice.amount == Decimal(1000)
    supplied = {
        (a.consumer_batch.recipe_version.recipe.slug, a.consumer_batch.cook_date): a.amount
        for a in rice.allocations.select_related("consumer_batch__recipe_version__recipe")
    }
    # The rice goes to the two bowl batches, not straight to the meals.
    assert supplied == {
        ("sample-chicken-rice-bowl", SAMPLE_SUNDAY): Decimal(600),
        ("sample-sesame-tofu-rice-bowl", SAMPLE_SUNDAY): Decimal(400),
    }
    assert not rice.allocations.filter(meal__isnull=False).exists()
    bowl = CookingBatch.objects.get(recipe_version__recipe__slug="sample-chicken-rice-bowl")
    assert list(bowl.allocations.values_list("meal", "amount")) == [
        (sp.meals["rice_600"].pk, Decimal(3))
    ]


def test_dated_plan_batches_per_version_and_cook_date(sp):
    batches = rebuild_batches(sp.plan)
    assert amounts(batches, day_of=lambda b: b.cook_date) == expected(SAMPLE_SUNDAY, SAMPLE_FRIDAY)
    assert batches == list(CookingBatch.objects.filter(pk__in=[b.pk for b in batches]).order_by())
    assert CookingBatch.objects.count() == len(batches) == 14
    # Every meal is fed by exactly one batch, on the latest cook date on or before it.
    for meal in sp.plan.meals.all():
        (allocation,) = meal.allocations.select_related("batch")
        assert allocation.batch.cook_date == max(d for d in sp.plan.cook_dates if d <= meal.date)
        assert allocation.batch.recipe_version == meal.recipe_version
    # A batch supplies exactly its amount.
    for batch in batches:
        assert sum(a.amount for a in batch.allocations.all()) == batch.amount


def test_components_are_cooked_on_the_downstream_batch_cook_date(sp):
    computed, errors = compute_batches(PlanView.from_plan(sp.plan))
    assert errors == []
    for batch in computed:
        for allocation in batch.allocations:
            if allocation.consumer is not None:
                assert allocation.consumer.cook_day == batch.cook_day
    # Components come before the batches that use them.
    sunday = [b.recipe_version.recipe.slug for b in computed if b.cook_day == SAMPLE_SUNDAY]
    assert sunday.index("sample-steamed-rice") < sunday.index("sample-chicken-rice-bowl")


def test_servings_override_beats_eaters(sp):
    meal = sp.meals["rice_600"]
    meal.servings_override = Decimal(4)
    meal.save(update_fields=["servings_override"])
    computed, _ = compute_batches(PlanView.from_plan(sp.plan))
    got = amounts(computed)
    assert got[("chicken-rice-bowl", SAMPLE_SUNDAY)] == Decimal(4)
    assert got[("steamed-rice", SAMPLE_SUNDAY)] == Decimal(1200)  # 4/2 x 400 + 400


def test_saved_plan_and_draft_compute_in_memory_on_relative_days(sp):
    for is_draft in (False, True):
        sp.template.is_draft = is_draft
        sp.template.save(update_fields=["is_draft"])
        computed, errors = compute_batches(PlanView.of(sp.template))
        assert errors == []
        assert amounts(computed) == expected(0, 5)
    assert not CookingBatch.objects.exists()
    assert not MealAllocation.objects.exists()


def test_compute_saves_nothing_for_a_dated_plan(sp):
    computed, _ = compute_batches(PlanView.of(sp.plan))
    assert len(computed) == 14
    assert not CookingBatch.objects.exists()


def test_a_component_served_alone_takes_its_serving_amount(sp):
    view = PlanView(
        household_id=sp.household.pk,
        cook_days=(0,),
        meals=(
            ViewMeal(sp.rice, day=1, slot="lunch", eaters=(sp.members["jo"], sp.members["max"])),
        ),
    )
    (batch,), errors = compute_batches(view)
    assert errors == []
    assert (batch.cook_day, batch.amount) == (0, Decimal(375))  # 2.5 servings x 150 g


def test_a_meal_before_the_first_cook_date_is_an_error(sp):
    sp.plan.cook_dates = [MONDAY, SAMPLE_FRIDAY]
    sp.plan.save(update_fields=["cook_dates"])
    computed, errors = compute_batches(PlanView.from_plan(sp.plan))
    assert codes(errors) == [NO_COOK_DAY]
    assert errors[0].meal.row == sp.meals["rice_600"]
    assert "before the first cook day" in errors[0].message
    # The other meals still compute; the rice batch now only feeds Monday's bowl.
    assert amounts(computed)[("steamed-rice", MONDAY)] == Decimal(400)

    with pytest.raises(PlanValidationError) as caught:
        rebuild_batches(sp.plan)
    assert codes(caught.value.errors) == [NO_COOK_DAY]
    assert not CookingBatch.objects.exists()


def other_household():
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    return Household.objects.create(owner=user, name="Other")


def test_eaters_must_belong_to_the_plan_household(sp):
    stranger = HouseholdMember.objects.create(household=other_household(), name="Stranger")
    sp.meals["rice_400"].eaters.add(stranger)
    _, errors = compute_batches(PlanView.from_plan(sp.plan))
    assert codes(errors) == [FOREIGN_EATER]
    assert "Stranger" not in errors[0].message
    with pytest.raises(PlanValidationError):
        rebuild_batches(sp.plan)


def test_a_meal_with_no_eaters_is_an_error(sp):
    sp.meals["rice_400"].eaters.clear()
    _, errors = compute_batches(PlanView.from_plan(sp.plan))
    assert codes(errors) == [NO_SERVINGS]


def make_version(
    slug, household=None, sealed=True, kind="dish", yield_amount=2, yield_unit="count", needs=()
):
    """A version with component lines `needs` ([(child, amount)]), sealed unless asked."""
    rule = RecipeVersion.objects.get(recipe__slug="sample-yogurt-parfait").storage_rule
    recipe = Recipe.objects.create(
        slug=slug, kind=kind, provenance_source="original", owner=household
    )
    version = RecipeVersion.objects.create(
        recipe=recipe,
        household=household,
        number=1,
        title=slug,
        yield_amount=Decimal(yield_amount),
        yield_unit=yield_unit,
        storage_rule=rule,
        content_hash=hash_content(slug),
    )
    for position, (child, amount) in enumerate(needs):
        RecipeComponent.objects.create(
            parent=version,
            child=child,
            position=position,
            amount=Decimal(amount),
            unit=child.yield_unit,
        )
    if sealed:
        version.seal()
    return version


def place(sp, version, slot="lunch", slot_index=0, eaters=("jo",)):
    meal = Meal.objects.create(
        plan=sp.plan, recipe_version=version, date=SAMPLE_SUNDAY, slot=slot, slot_index=slot_index
    )
    meal.eaters.set([sp.members[name] for name in eaters])
    return meal


def test_a_component_listed_twice_takes_one_allocation(sp):
    bowl = make_version("double-rice-bowl", needs=[(sp.rice, 200), (sp.rice, 100)])
    place(sp, bowl)
    rebuild_batches(sp.plan)
    rice = sp.rice_batch()
    bowl_batch = sp.plan.batches.get(recipe_version=bowl)
    taken = rice.allocations.filter(consumer_batch=bowl_batch).values_list("amount", flat=True)
    assert list(taken) == [Decimal(150)]  # 1 serving / 2 x (200 + 100)
    assert rice.amount == Decimal(1150)


def test_rounded_allocations_sum_to_the_batch_amount(sp):
    for index in range(2):
        third = make_version(f"third-{index}", yield_amount=3, needs=[(sp.rice, 100)])
        place(sp, third, slot="breakfast", slot_index=index)
    computed, errors = compute_batches(PlanView.from_plan(sp.plan))
    assert errors == []
    rice = next(b for b in computed if b.recipe_version == sp.rice)
    thirds = [a.amount for a in rice.allocations if a.amount < 100]
    assert thirds == [Decimal("33.333")] * 2  # 1 serving / 3 x 100 each
    assert rice.amount == Decimal("1066.666")

    rebuild_batches(sp.plan)
    saved = sp.rice_batch()
    assert saved.amount == Decimal("1066.666")
    assert sum(saved.allocations.values_list("amount", flat=True)) == saved.amount


def test_a_component_with_no_serving_size_cannot_be_served_alone(sp):
    sauce = make_version("bare-sauce", kind="component", yield_amount=500, yield_unit="mL")
    view = PlanView(
        household_id=sp.household.pk,
        cook_days=(0,),
        meals=(ViewMeal(sauce, day=0, slot="snack", eaters=(sp.members["jo"],)),),
    )
    computed, errors = compute_batches(view)
    assert computed == []
    assert codes(errors) == [NO_SERVING_AMOUNT]


def test_only_sealed_versions_the_household_can_see_are_planned_with(sp):
    meal = ViewMeal(
        recipe_version=make_version("draft", household=sp.household, sealed=False),
        day=1,
        slot="lunch",
        eaters=(sp.members["jo"],),
    )
    secret = ViewMeal(
        recipe_version=make_version("secret", household=other_household()),
        day=1,
        slot="dinner",
        eaters=(sp.members["jo"],),
    )
    view = PlanView(household_id=sp.household.pk, cook_days=(0,), meals=(meal, secret))
    computed, errors = compute_batches(view)
    assert computed == []
    assert codes(errors) == [UNSEALED_VERSION, FOREIGN_VERSION]
    assert "secret" not in errors[1].message


def test_rebuild_keeps_batch_rows_and_their_prep_by_identity(sp):
    first = {(b.recipe_version_id, b.cook_date): b.pk for b in rebuild_batches(sp.plan)}
    rice = sp.rice_batch()
    step = rice.recipe_version.steps.first()
    task = PrepTask.objects.create(batch=rice, kind=PrepKind.STEP, step=step, checked=True)
    rice.state = "in_progress"
    rice.save(update_fields=["state"])

    # Max skips Monday's tofu bowl, and Thursday's sesame chicken comes off the plan.
    sp.meals["rice_400"].eaters.remove(sp.members["max"])
    sp.plan.meals.get(recipe_version__recipe__slug="sample-sesame-chicken-green-beans").delete()
    second = {(b.recipe_version_id, b.cook_date): b.pk for b in rebuild_batches(sp.plan)}

    gone = sp.versions["sesame-chicken-green-beans"].pk
    assert second == {key: pk for key, pk in first.items() if key[0] != gone}
    rice.refresh_from_db()
    assert rice.amount == Decimal(760)  # 600 + 1/2 x 320
    assert rice.state == "in_progress"
    task.refresh_from_db()
    assert task.checked
    sauce = CookingBatch.objects.get(recipe_version=sp.versions["sesame-ginger-sauce"])
    assert sauce.amount == Decimal(30)  # 1 / 2 x 60, only Jo's tofu bowl now
    assert MealAllocation.objects.filter(batch__plan=sp.plan).count() == sum(
        b.allocations.count() for b in CookingBatch.objects.all()
    )


def test_rebuild_is_stable(sp):
    first = rebuild_batches(sp.plan)
    allocations = MealAllocation.objects.count()
    second = rebuild_batches(sp.plan)
    assert [b.pk for b in first] == [b.pk for b in second]
    assert MealAllocation.objects.count() == allocations == 13 + 7


def test_query_counts_stay_bounded(sp, django_assert_max_num_queries):
    # Meals, eaters, two component levels, and ingredients; then the batch writes.
    with django_assert_max_num_queries(6):
        compute_batches(PlanView.of(sp.template))
    with django_assert_max_num_queries(13):
        rebuild_batches(sp.plan)
    with django_assert_max_num_queries(13):
        rebuild_batches(sp.plan)
