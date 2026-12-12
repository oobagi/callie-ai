"""Manual edits, snapshots, revisions, and Undo (#19) on the sample plan (#69)."""

import datetime
import threading
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db import connection

from accounts.models import Household, HouseholdMember
from accounts.scoping import StaleRevision as ScopingStaleRevision
from ai.models import GenerationRun, RunKind
from catalog.models import Recipe, RecipeVersion, hash_content
from planning.models import (
    ChangeSource,
    CookingBatch,
    Meal,
    MealPlan,
    PlanChange,
    PlanState,
    PlanTemplate,
    PrepTask,
    ShoppingItem,
    TemplateMeal,
)
from planning.services.batches import PlanValidationError
from planning.services.edits import (
    Actor,
    AddCookDay,
    AddMeal,
    ChangeEaters,
    ChangeRecipe,
    ChangeServings,
    DeleteMeal,
    EditError,
    MoveMeal,
    NothingToUndo,
    StaleRevision,
    apply_edit,
    snapshot,
    undo,
)
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
WEDNESDAY = SAMPLE_SUNDAY + 3 * DAY


@pytest.fixture
def sp():
    sp = sample_plan()
    rebuild_prep(sp.plan)
    rebuild_shopping(sp.plan)
    return sp


@pytest.fixture
def me(sp):
    return Actor(sp.household.owner, ChangeSource.MANUAL)


def edit(sp, op, actor):
    return apply_edit(sp.plan, op, sp.plan.revision, actor)


def plan_state(plan):
    """Everything an edit could touch, to compare before and after."""
    plan = MealPlan.objects.get(pk=plan.pk)
    return (
        plan.revision,
        snapshot(plan),
        sorted(plan.batches.values_list("recipe_version", "cook_date", "amount")),
        sorted(plan.shopping_items.values_list("cook_date", "ingredient", "amount", "checked")),
        PlanChange.objects.count(),
    )


def rice_amount(sp):
    return sp.rice_batch().amount


def test_each_change_stores_a_snapshot_and_bumps_the_revision(sp, me):
    meal = sp.meals["rice_600"]
    before = snapshot(sp.plan)
    change = edit(sp, ChangeServings(meal, Decimal("6")), me)

    assert sp.plan.revision == 2 == MealPlan.objects.get(pk=sp.plan.pk).revision
    assert change.plan == sp.plan and change.template is None
    assert change.before == before
    assert change.actor == sp.household.owner and change.source == ChangeSource.MANUAL
    assert change.summary == "Set Sun Dec 13 dinner to 6 servings"
    meal.refresh_from_db()
    assert meal.servings_override == Decimal("6")

    edit(sp, ChangeServings(meal, None), me)
    assert sp.plan.revision == 3
    assert sp.plan.changes.count() == 2


def test_servings_change_recalculates_batches_and_shopping(sp, me):
    rice = rice_amount(sp)
    line = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient=sp.raw_rice)
    raw = line.amount
    meal = sp.meals["rice_600"]
    # 600 g of rice for 3 servings (Jo 1, Max 1.5, Lily 0.5); 6 servings doubles it.
    edit(sp, ChangeServings(meal, 6), me)
    assert rice_amount(sp) == rice + Decimal("600")
    line.refresh_from_db()
    assert line.amount > raw


def test_stale_revision_raises_and_changes_nothing(sp, me):
    edit(sp, ChangeServings(sp.meals["rice_600"], 6), me)
    state = plan_state(sp.plan)
    with pytest.raises(StaleRevision) as caught:
        apply_edit(sp.plan, DeleteMeal(sp.meals["freezes"]), 1, me)
    assert caught.value.current == 2
    with pytest.raises(StaleRevision):
        undo(sp.plan, 1, me)
    assert plan_state(sp.plan) == state


def test_undo_twice_steps_back_twice(sp, me):
    original = plan_state(sp.plan)
    edit(sp, DeleteMeal(sp.meals["freezes"]), me)
    after_first = plan_state(sp.plan)
    edit(sp, ChangeServings(sp.meals["rice_600"], 6), me)
    assert sp.plan.revision == 3

    undone = undo(sp.plan, sp.plan.revision, me)
    assert undone.summary == "Set Sun Dec 13 dinner to 6 servings"
    assert sp.plan.revision == 4
    assert plan_state(sp.plan)[1:3] == after_first[1:3]

    undo(sp.plan, sp.plan.revision, me)
    assert sp.plan.revision == 5
    assert plan_state(sp.plan)[1:3] == original[1:3]
    assert not sp.plan.changes.exists()
    with pytest.raises(NothingToUndo):
        undo(sp.plan, sp.plan.revision, me)


def test_undo_brings_back_a_deleted_meal_with_its_id_and_eaters(sp, me):
    meal = sp.meals["freezes"]
    eaters = set(meal.eaters.all())
    edit(sp, DeleteMeal(meal), me)
    assert not Meal.objects.filter(pk=meal.pk).exists()

    undo(sp.plan, sp.plan.revision, me)
    restored = Meal.objects.get(pk=meal.pk)
    assert set(restored.eaters.all()) == eaters
    assert (restored.date, restored.slot, restored.recipe_version) == (
        meal.date,
        meal.slot,
        meal.recipe_version,
    )
    # Recalculated: it freezes again and has its thaw task back.
    assert restored.is_frozen
    assert PrepTask.objects.filter(meal=restored).exists()


def test_undo_removes_an_added_meal(sp, me):
    count = sp.plan.meals.count()
    edit(sp, AddMeal(sp.rice, WEDNESDAY, "lunch", eaters=[sp.members["jo"]]), me)
    assert sp.plan.meals.count() == count + 1
    undo(sp.plan, sp.plan.revision, me)
    assert sp.plan.meals.count() == count


def test_checks_stay_on_rows_that_still_exist(sp, me):
    rinse = PrepTask.objects.get(batch=sp.rice_batch(), step__key="rinse")
    rinse.checked = True
    rinse.save()
    line = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient=sp.raw_rice)
    line.checked, line.user_amount = True, Decimal("2000")
    line.save()

    edit(sp, ChangeServings(sp.meals["rice_600"], 6), me)
    edit(sp, DeleteMeal(sp.meals["cannot_freeze"]), me)
    undo(sp.plan, sp.plan.revision, me)

    rinse.refresh_from_db()
    line.refresh_from_db()
    assert rinse.checked
    assert line.checked and line.user_amount == Decimal("2000")


def test_undo_restores_checks_and_amounts_on_lines_it_recreates(sp, me):
    rice = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient=sp.raw_rice)
    rice.checked = True
    rice.save()
    tofu = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient__slug="sample-firm-tofu")
    tofu.user_amount = Decimal("750")
    tofu.save()
    rinse = PrepTask.objects.get(batch=sp.rice_batch(), step__key="rinse")
    rinse.checked = True
    rinse.save()
    lines = sp.plan.shopping_items.count()

    # Deleting both rice bowls drops the rice and tofu lines and the rice batch's steps.
    edit(sp, DeleteMeal(sp.meals["rice_600"]), me)
    edit(sp, DeleteMeal(sp.meals["rice_400"]), me)
    assert not ShoppingItem.objects.filter(pk__in=[rice.pk, tofu.pk]).exists()
    assert not PrepTask.objects.filter(pk=rinse.pk).exists()

    undo(sp.plan, sp.plan.revision, me)
    undo(sp.plan, sp.plan.revision, me)

    assert sp.plan.shopping_items.count() == lines
    rice = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient=sp.raw_rice)
    tofu = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient__slug="sample-firm-tofu")
    assert rice.checked and rice.user_amount is None
    assert not tofu.checked and tofu.user_amount == Decimal("750")
    batch = sp.rice_batch()
    assert PrepTask.objects.get(batch=batch, step__key="rinse").checked
    assert batch.state == "in_progress"


def test_undo_keeps_checks_made_after_the_edit(sp, me):
    line = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient=sp.raw_rice)
    line.checked = True
    line.save()
    edit(sp, ChangeServings(sp.meals["rice_600"], 6), me)
    line.refresh_from_db()
    line.checked = False
    line.save()

    undo(sp.plan, sp.plan.revision, me)
    line.refresh_from_db()
    assert not line.checked


def test_editing_a_dated_plan_never_touches_its_saved_plan(sp, me):
    template = sp.template
    meals = list(TemplateMeal.objects.filter(template=template).values())
    edit(sp, ChangeRecipe(sp.meals["rice_600"], sp.versions["red-lentil-soup"]), me)
    edit(sp, DeleteMeal(sp.meals["freezes"]), me)
    edit(sp, AddCookDay(WEDNESDAY), me)
    undo(sp.plan, sp.plan.revision, me)
    template.refresh_from_db()
    assert template.revision == 1
    assert list(TemplateMeal.objects.filter(template=template).values()) == meals
    assert not template.changes.exists()


def test_change_recipe(sp, me):
    meal = sp.meals["rice_600"]
    soup = sp.versions["red-lentil-soup"]
    change = edit(sp, ChangeRecipe(meal, soup), me)
    meal.refresh_from_db()
    assert meal.recipe_version == soup
    assert change.summary.startswith("Changed Sun Dec 13 dinner from ")
    assert sp.plan.batches.filter(recipe_version=soup, cook_date=SAMPLE_SUNDAY).exists()


def test_change_eaters(sp, me):
    meal = sp.meals["rice_600"]
    rice = rice_amount(sp)
    change = edit(sp, ChangeEaters(meal, [sp.members["jo"].pk]), me)
    assert set(meal.eaters.all()) == {sp.members["jo"]}
    assert change.summary == "Changed who eats Sun Dec 13 dinner: Jo"
    # 3 servings became 1, so the batch drops by 400 g.
    assert rice_amount(sp) == rice - Decimal("400")


def test_move_meal_goes_last_in_its_new_slot(sp, me):
    meal = sp.meals["freezes"]
    other = sp.meals["rice_400"]  # Monday lunch
    change = edit(sp, MoveMeal(meal, other.date, "lunch"), me)
    meal.refresh_from_db()
    assert (meal.date, meal.slot, meal.slot_index) == (other.date, "lunch", other.slot_index + 1)
    assert change.summary.endswith("to Mon Dec 14 lunch")
    # Monday is within fridge life of Sunday's cooking, so it no longer freezes.
    assert not meal.is_frozen


def test_add_meal(sp, me):
    change = edit(
        sp,
        AddMeal(sp.rice, WEDNESDAY, "lunch", eaters=[sp.members["max"]], servings="2.5"),
        me,
    )
    meal = sp.plan.meals.get(date=WEDNESDAY, slot="lunch")
    assert meal.servings_override == Decimal("2.5")
    assert set(meal.eaters.all()) == {sp.members["max"]}
    assert meal.allocations.get().batch == sp.rice_batch()
    assert change.summary == "Added Steamed white rice to Wed Dec 16 lunch"


def test_delete_meal(sp, me):
    meal = sp.meals["cannot_freeze"]
    edit(sp, DeleteMeal(meal), me)
    assert not Meal.objects.filter(pk=meal.pk).exists()
    # It was the only tuna pasta salad, so its batch goes too.
    assert not sp.plan.batches.filter(recipe_version=meal.recipe_version).exists()


def test_add_cook_day_gives_later_meals_new_batches(sp, me):
    meal = sp.meals["past_freezer"]  # Wednesday dinner, cooked Sunday
    change = edit(sp, AddCookDay(WEDNESDAY), me)
    assert sp.plan.cook_dates == [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]
    assert MealPlan.objects.get(pk=sp.plan.pk).cook_dates == sp.plan.cook_dates
    assert change.before["cook_days"] == [SAMPLE_SUNDAY.isoformat(), SAMPLE_FRIDAY.isoformat()]
    assert meal.allocations.get().batch.cook_date == WEDNESDAY
    meal.refresh_from_db()
    assert not meal.is_frozen

    with pytest.raises(EditError, match="already a cook day"):
        edit(sp, AddCookDay(WEDNESDAY), me)
    undo(sp.plan, sp.plan.revision, me)
    assert MealPlan.objects.get(pk=sp.plan.pk).cook_dates == [SAMPLE_SUNDAY, SAMPLE_FRIDAY]
    assert not CookingBatch.objects.filter(plan=sp.plan, cook_date=WEDNESDAY).exists()


def test_bad_edits_change_nothing(sp, me):
    state = plan_state(sp.plan)
    outside = SAMPLE_SUNDAY + 7 * DAY
    bad = [
        (MoveMeal(sp.meals["freezes"], outside, "dinner"), EditError),
        (MoveMeal(sp.meals["freezes"], 3, "dinner"), EditError),
        (MoveMeal(sp.meals["freezes"], WEDNESDAY, "brunch"), EditError),
        (ChangeServings(sp.meals["freezes"], 0), EditError),
        (ChangeServings(sp.meals["freezes"], "lots"), EditError),
        # Too small to store, too big for the field, or not a number at all.
        (ChangeServings(sp.meals["freezes"], "0.0001"), EditError),
        (ChangeServings(sp.meals["freezes"], 1e10), EditError),
        (ChangeServings(sp.meals["freezes"], "1e30"), EditError),
        (ChangeServings(sp.meals["freezes"], "-1e30"), EditError),
        (ChangeServings(sp.meals["freezes"], "NaN"), EditError),
        (ChangeServings(sp.meals["freezes"], float("nan")), EditError),
        (ChangeServings(sp.meals["freezes"], "Infinity"), EditError),
        (ChangeServings(sp.meals["freezes"], True), EditError),
        (AddMeal(sp.rice, WEDNESDAY, "lunch", servings="1e30"), EditError),
        (AddCookDay(outside), EditError),
        # No eaters and no servings: the plan would have a meal with no servings.
        (AddMeal(sp.rice, WEDNESDAY, "lunch"), PlanValidationError),
    ]
    for op, error in bad:
        with pytest.raises(error):
            edit(sp, op, me)
    assert plan_state(sp.plan) == state


def test_actor_sources(sp):
    with pytest.raises(ValueError, match="Unknown change source"):
        Actor(sp.household.owner, "robot")
    for source in ChangeSource.values:
        agent = "Desk agent" if source == ChangeSource.CONNECTED_AGENT else None
        actor = Actor(sp.household.owner, source, agent=agent)
        change = edit(sp, ChangeServings(sp.meals["rice_600"], 4), actor)
        assert change.source == source
        assert change.agent == (agent or "")
    with pytest.raises(ValueError, match="needs its name"):
        Actor(sp.household.owner, ChangeSource.CONNECTED_AGENT)


def test_another_household_gets_not_found_and_nothing_changes(sp, me):
    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=stranger, name="Other")
    theirs = HouseholdMember.objects.create(household=household, name="Sam", is_owner=True)
    their_plan = MealPlan.objects.create(
        household=household, start_date=SAMPLE_SUNDAY, days=7, cook_dates=[SAMPLE_SUNDAY]
    )
    their_meal = Meal.objects.create(
        plan=their_plan, recipe_version=sp.rice, date=SAMPLE_SUNDAY, slot="dinner"
    )
    state = plan_state(sp.plan)

    for user in (stranger, AnonymousUser(), None):
        actor = Actor(user, ChangeSource.MANUAL)
        with pytest.raises(MealPlan.DoesNotExist):
            edit(sp, ChangeServings(sp.meals["rice_600"], 6), actor)
        with pytest.raises(MealPlan.DoesNotExist):
            undo(sp.plan, sp.plan.revision, actor)
    with pytest.raises(PlanTemplate.DoesNotExist):
        apply_edit(
            sp.template, AddCookDay(3), sp.template.revision, Actor(stranger, ChangeSource.MANUAL)
        )
    with pytest.raises(Meal.DoesNotExist):
        edit(sp, DeleteMeal(their_meal), me)
    with pytest.raises(HouseholdMember.DoesNotExist):
        edit(sp, ChangeEaters(sp.meals["rice_600"], [theirs]), me)
    assert plan_state(sp.plan) == state
    assert Meal.objects.filter(pk=their_meal.pk).exists()


def test_removed_plan_cannot_be_edited(sp, me):
    MealPlan.objects.filter(pk=sp.plan.pk).update(state=PlanState.REMOVED)
    with pytest.raises(EditError, match="removed"):
        edit(sp, ChangeServings(sp.meals["rice_600"], 6), me)


def test_saved_plan_edits_and_undo(sp, me):
    template = sp.template
    shopping = ShoppingItem.objects.count()
    meal = template.meals.get(day=0, slot="dinner")
    before = snapshot(template)
    assert before["cook_days"] == [0, 5]

    change = apply_edit(template, MoveMeal(meal, 2, "lunch"), template.revision, me)
    assert change.template == template and change.plan is None
    assert change.before == before
    assert template.revision == 2
    meal.refresh_from_db()
    assert (meal.day, meal.slot) == (2, "lunch")

    apply_edit(template, AddCookDay(3), template.revision, me)
    assert PlanTemplate.objects.get(pk=template.pk).cook_days == [0, 3, 5]
    with pytest.raises(EditError):
        apply_edit(template, AddCookDay(SAMPLE_SUNDAY), template.revision, me)

    undo(template, template.revision, me)
    undo(template, template.revision, me)
    assert snapshot(template) == before
    assert template.revision == 5
    # Saved plans have no batches or shopping lines.
    assert ShoppingItem.objects.count() == shopping


def test_draft_meal_with_no_servings_is_rejected(sp, me):
    draft = PlanTemplate.objects.create(
        household=sp.household, days=3, cook_days=[0], is_draft=True
    )
    with pytest.raises(PlanValidationError):
        apply_edit(draft, AddMeal(sp.rice, 1, "dinner"), draft.revision, me)
    assert not draft.meals.exists()
    assert PlanTemplate.objects.get(pk=draft.pk).revision == 1


def test_callie_change_records_its_run_and_refuses_another_households(sp):
    week = datetime.date(2026, 12, 14)
    mine = GenerationRun.objects.create(
        household=sp.household, kind=RunKind.NEW_PLAN, week_start=week
    )
    owner = sp.household.owner
    change = edit(sp, ChangeServings(sp.meals["rice_600"], 4), Actor(owner, "callie", run=mine))
    assert change.run == mine

    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=stranger, name="Other")
    theirs = GenerationRun.objects.create(
        household=household, kind=RunKind.NEW_PLAN, week_start=week
    )
    state = plan_state(sp.plan)
    with pytest.raises(ValidationError):
        edit(sp, ChangeServings(sp.meals["rice_600"], 6), Actor(owner, "callie", run=theirs))
    assert plan_state(sp.plan) == state


def test_servings_keep_three_places(sp, me):
    meal = sp.meals["rice_600"]
    edit(sp, ChangeServings(meal, "0.0005"), me)
    meal.refresh_from_db()
    assert meal.servings_override == Decimal("0.001")
    edit(sp, ChangeServings(meal, "1000"), me)
    meal.refresh_from_db()
    assert meal.servings_override == Decimal("1000")
    # Fits the field, but its batch would not: refused, and nothing changes.
    state = plan_state(sp.plan)
    with pytest.raises(EditError, match="too large"):
        edit(sp, ChangeServings(meal, "999999999.999"), me)
    assert plan_state(sp.plan) == state


def test_revision_can_be_digits_from_a_form(sp, me):
    assert StaleRevision is ScopingStaleRevision
    apply_edit(sp.plan, ChangeServings(sp.meals["rice_600"], 4), " 1 ", me)
    assert sp.plan.revision == 2
    undo(sp.plan, "2", me)
    assert sp.plan.revision == 3
    with pytest.raises(StaleRevision):
        apply_edit(sp.plan, ChangeServings(sp.meals["rice_600"], 4), "2", me)
    state = plan_state(sp.plan)
    for revision in ("three", "3.0", "", "-3", "³", None, 3.0, True, [3]):
        with pytest.raises(EditError, match="Not a plan revision"):
            apply_edit(sp.plan, ChangeServings(sp.meals["rice_600"], 6), revision, me)
    assert plan_state(sp.plan) == state


def _version(sp, slug, household=None, sealed=True):
    recipe = Recipe.objects.create(slug=slug, kind="dish", provenance_source="original")
    version = RecipeVersion.objects.create(
        recipe=recipe,
        household=household,
        number=1,
        title=slug,
        yield_amount=Decimal(2),
        yield_unit="count",
        storage_rule=sp.rice.storage_rule,
        content_hash=hash_content(slug),
    )
    if sealed:
        version.seal()
    return version


def test_another_households_or_unsealed_recipe_is_refused(sp, me):
    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=stranger, name="Other")
    theirs = _version(sp, "their-private-edit", household=household)
    draft = _version(sp, "unfinished-draft", sealed=False)
    meal = sp.meals["rice_600"]
    state = plan_state(sp.plan)

    for op in (ChangeRecipe(meal, theirs), AddMeal(theirs, WEDNESDAY, "lunch", servings=1)):
        with pytest.raises(RecipeVersion.DoesNotExist):
            edit(sp, op, me)
    for op in (ChangeRecipe(meal, draft), AddMeal(draft, WEDNESDAY, "lunch", servings=1)):
        with pytest.raises(EditError, match="isn't finished yet"):
            edit(sp, op, me)
    assert plan_state(sp.plan) == state

    mine = _version(sp, "my-private-edit", household=sp.household)
    edit(sp, ChangeRecipe(meal, mine), me)
    meal.refresh_from_db()
    assert meal.recipe_version == mine


@pytest.mark.django_db(transaction=True)
def test_two_edits_at_the_same_revision_exactly_one_wins():
    sp = sample_plan()
    rebuild_prep(sp.plan)
    rebuild_shopping(sp.plan)
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    ops = [ChangeServings(sp.meals["rice_600"], 6), DeleteMeal(sp.meals["freezes"])]
    barrier = threading.Barrier(len(ops))
    wins, stale = [], []

    def go(op):
        try:
            barrier.wait()
            wins.append(apply_edit(MealPlan.objects.get(pk=sp.plan.pk), op, 1, me))
        except StaleRevision:
            stale.append(op)
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(op,)) for op in ops]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(wins) == 1 and len(stale) == 1
    assert MealPlan.objects.get(pk=sp.plan.pk).revision == 2
    assert PlanChange.objects.filter(plan=sp.plan).count() == 1
    loser = stale[0]
    if isinstance(loser, DeleteMeal):
        assert Meal.objects.filter(pk=sp.meals["freezes"].pk).exists()
    else:
        assert Meal.objects.get(pk=sp.meals["rice_600"].pk).servings_override is None
