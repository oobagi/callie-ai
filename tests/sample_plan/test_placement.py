"""Calendar placement, clashes, Remove, and Save to library (#20) on the sample plan (#69)."""

import dataclasses
import datetime
import threading
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db import connection

from accounts.models import Household, HouseholdMember
from accounts.scoping import StaleRevision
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
from planning.services.edits import (
    Actor,
    AddCookDay,
    ChangeServings,
    EditError,
    apply_edit,
    snapshot,
    undo,
)
from planning.services.library import save_to_library
from planning.services.placement import (
    KEEP_BOTH,
    KEEP_EXISTING,
    REPLACE,
    PlacementError,
    apply_placement,
    preview_placement,
    remove_plan,
)
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from planning.services.warnings import plan_warnings
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
MONDAY = SAMPLE_SUNDAY + DAY
NEXT_SUNDAY = SAMPLE_SUNDAY + 7 * DAY
WEEK_AFTER = SAMPLE_SUNDAY + 14 * DAY


@pytest.fixture
def sp():
    sp = sample_plan()
    rebuild_prep(sp.plan)
    rebuild_shopping(sp.plan)
    return sp


@pytest.fixture
def me(sp):
    return Actor(sp.household.owner, ChangeSource.MANUAL)


@pytest.fixture
def stranger(sp):
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=user, name="Other")
    HouseholdMember.objects.create(household=household, name="Sam", is_owner=True)
    return household


def quesadillas(sp):
    return sp.versions["black-bean-quesadillas"]


def counts():
    return (
        MealPlan.objects.count(),
        Meal.objects.count(),
        PlanTemplate.objects.count(),
        TemplateMeal.objects.count(),
        CookingBatch.objects.count(),
        ShoppingItem.objects.count(),
        PlanChange.objects.count(),
    )


def dated_shape(plan):
    """A dated plan's meals and cook days by relative day, without ids."""
    start = plan.start_date
    meals = sorted(
        (
            (meal.date - start).days,
            meal.slot,
            meal.slot_index,
            meal.recipe_version_id,
            tuple(sorted(meal.eaters.values_list("pk", flat=True))),
            meal.servings_override,
        )
        for meal in plan.meals.all()
    )
    return sorted((day - start).days for day in plan.cook_dates), meals


def template_shape(template):
    meals = sorted(
        (
            meal.day,
            meal.slot,
            meal.slot_index,
            meal.recipe_version_id,
            tuple(sorted(meal.eaters.values_list("pk", flat=True))),
            meal.servings_override,
        )
        for meal in template.meals.all()
    )
    return sorted(template.cook_days), meals


def test_preview_dates_the_saved_plan_and_saves_nothing(sp):
    before = counts()
    preview = preview_placement(sp.household, sp.template, NEXT_SUNDAY)

    assert counts() == before
    assert preview.clashes == ()
    assert preview.days == 7 and preview.name == "Sample week"
    assert preview.cook_dates == (NEXT_SUNDAY, NEXT_SUNDAY + 5 * DAY)
    assert len(preview.meals) == sp.template.meals.count()
    assert {meal.day for meal in preview.meals} == {NEXT_SUNDAY + n * DAY for n in range(7)}
    # The same warnings as the saved plan, on dated, unsaved meals.
    expected = [(w.kind, w.meal.recipe_version.pk) for w in plan_warnings(sp.template)]
    assert expected
    assert [(w.kind, w.meal.recipe_version.pk) for w in preview.warnings] == expected
    assert all(w.target_id is None for w in preview.warnings)


def test_apply_copies_the_saved_plan_with_its_own_batches_prep_and_shopping(sp, me):
    template_before = template_shape(sp.template)
    preview = preview_placement(sp.household, sp.template, NEXT_SUNDAY)
    plan = apply_placement(preview, {}, me)

    assert plan.household == sp.household and plan.source_template == sp.template
    assert plan.placement_key == preview.placement_key
    assert (plan.start_date, plan.days, plan.name) == (NEXT_SUNDAY, 7, "Sample week")
    assert plan.state == PlanState.UPCOMING and plan.revision == 1
    assert dated_shape(plan) == template_before
    assert plan.batches.exists()
    assert PrepTask.objects.filter(batch__plan=plan).exists()
    assert plan.shopping_items.exists()
    # The first placement's own rows match the new one's.
    assert plan.batches.count() == sp.plan.batches.count()
    assert plan.shopping_items.count() == sp.plan.shopping_items.count()
    assert template_shape(sp.template) == template_before


def test_placing_one_plan_twice_gives_two_independent_dated_plans(sp, me):
    first = apply_placement(preview_placement(sp.household, sp.template, NEXT_SUNDAY), None, me)
    second = apply_placement(preview_placement(sp.household, sp.template, WEEK_AFTER), None, me)
    assert first.pk != second.pk and first.placement_key != second.placement_key
    second_before = dated_shape(second)
    template_before = template_shape(sp.template)

    meal = first.meals.get(date=NEXT_SUNDAY, slot="dinner")
    apply_edit(first, ChangeServings(meal, 9), first.revision, me)
    assert dated_shape(second) == second_before
    assert template_shape(sp.template) == template_before

    apply_edit(sp.template, AddCookDay(3), sp.template.revision, me)
    assert MealPlan.objects.get(pk=second.pk).cook_dates == [WEEK_AFTER, WEEK_AFTER + 5 * DAY]


@pytest.mark.parametrize("by_recipe", [True, False])
def test_a_recipe_becomes_a_hidden_one_day_plan(sp, me, by_recipe):
    version = quesadillas(sp)
    source = version.recipe if by_recipe else version
    preview = preview_placement(sp.household, source, NEXT_SUNDAY, "lunch")
    assert preview.recipe_version == version and preview.revision is None
    assert preview.days == 1 and preview.cook_dates == (NEXT_SUNDAY,)
    (meal,) = preview.meals
    assert (meal.day, meal.slot, meal.slot_index) == (NEXT_SUNDAY, "lunch", 0)
    templates = PlanTemplate.objects.count()

    plan = apply_placement(preview, None, me)

    template = plan.source_template
    assert PlanTemplate.objects.count() == templates + 1
    assert template.is_hidden and not template.is_draft
    assert (template.days, template.cook_days, template.name) == (1, [0], version.title)
    assert template_shape(template) == dated_shape(plan)
    members = tuple(sorted(sp.household.members.values_list("pk", flat=True)))
    assert dated_shape(plan) == ([0], [(0, "lunch", 0, version.pk, members, None)])
    assert plan.name == version.title and plan.days == 1
    assert plan.batches.filter(recipe_version=version, cook_date=NEXT_SUNDAY).exists()
    assert plan.shopping_items.exists()


def test_recipe_uses_the_households_own_edit(sp, me):
    recipe = quesadillas(sp).recipe
    mine = _version(sp, recipe=recipe, household=sp.household, number=2)
    preview = preview_placement(sp.household, recipe, NEXT_SUNDAY, "dinner")
    assert preview.recipe_version == mine


def test_keep_existing_drops_the_new_meal(sp, me):
    sunday_dinner = sp.meals["rice_600"]
    preview = preview_placement(sp.household, sp.template, SAMPLE_SUNDAY)
    assert len(preview.clashes) == sp.template.meals.count()
    clash = next(c for c in preview.clashes if c.date == SAMPLE_SUNDAY and c.slot == "dinner")
    assert clash.key == f"{SAMPLE_SUNDAY.isoformat()}/dinner/0"
    assert clash.existing == (sunday_dinner,)
    assert [meal.recipe_version for meal in clash.new] == [sunday_dinner.recipe_version]

    choices = {c.key: KEEP_BOTH for c in preview.clashes} | {clash.key: KEEP_EXISTING}
    plan = apply_placement(preview, choices, me)

    assert not plan.meals.filter(date=SAMPLE_SUNDAY, slot="dinner").exists()
    assert plan.meals.count() == sp.template.meals.count() - 1
    assert Meal.objects.filter(pk=sunday_dinner.pk).exists()


def test_keep_existing_for_every_meal_places_nothing(sp, me):
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    before = counts()
    with pytest.raises(PlacementError, match="Nothing to place"):
        apply_placement(preview, {clash.key: KEEP_EXISTING}, me)
    assert counts() == before


def test_keep_both_leaves_both_rows_without_renumbering(sp, me):
    old = sp.meals["rice_600"]
    old_plan = snapshot(sp.plan)
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    plan = apply_placement(preview, {clash.key: KEEP_BOTH}, me)

    rows = Meal.objects.filter(
        plan__household=sp.household, date=SAMPLE_SUNDAY, slot="dinner"
    ).order_by("id")
    assert [(row.plan_id, row.slot_index) for row in rows] == [(sp.plan.pk, 0), (plan.pk, 0)]
    old.refresh_from_db()
    assert old.slot_index == 0
    assert snapshot(MealPlan.objects.get(pk=sp.plan.pk)) == old_plan
    assert not PlanChange.objects.exists()

    # The next placement there clashes with both.
    again = preview_placement(sp.household, sp.versions["turkey-chili"], SAMPLE_SUNDAY, "dinner")
    (clash,) = again.clashes
    assert {row.plan_id for row in clash.existing} == {sp.plan.pk, plan.pk}


def test_replace_logs_a_calendar_clash_change_that_undo_reverts(sp, me):
    old = sp.meals["rice_600"]
    before = snapshot(sp.plan)
    rice = sp.rice_batch().amount
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    plan = apply_placement(preview, {clash.key: REPLACE}, me)

    assert not Meal.objects.filter(pk=old.pk).exists()
    assert plan.meals.get().recipe_version == quesadillas(sp)
    change = PlanChange.objects.get()
    assert change.plan == sp.plan and change.source == ChangeSource.CALENDAR_CLASH
    assert change.actor == sp.household.owner
    assert change.before == before
    assert "Sun Dec 13 dinner" in change.summary
    sp.plan.refresh_from_db()
    assert sp.plan.revision == 2
    # The old plan recalculated: its rice batch no longer feeds that dinner.
    assert sp.rice_batch().amount < rice

    undo(sp.plan, sp.plan.revision, me)
    assert snapshot(sp.plan) == before
    assert Meal.objects.filter(pk=old.pk).exists()
    assert sp.rice_batch().amount == rice
    assert Meal.objects.filter(pk=plan.meals.get().pk).exists()


def test_replace_across_two_plans_logs_a_change_on_each(sp, me):
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    middle = apply_placement(preview, {clash.key: KEEP_BOTH}, me)

    preview = preview_placement(sp.household, sp.versions["turkey-chili"], SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    newest = apply_placement(preview, {clash.key: REPLACE}, me)

    assert not middle.meals.exists() and not sp.plan.meals.filter(date=SAMPLE_SUNDAY, slot="dinner")
    assert newest.meals.count() == 1
    changes = PlanChange.objects.filter(source=ChangeSource.CALENDAR_CLASH)
    assert {change.plan_id for change in changes} == {sp.plan.pk, middle.pk}


def test_every_clash_needs_a_known_choice(sp, me):
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    before = counts()
    for choices in (
        None,
        {},
        {clash.key: "maybe"},
        {clash.key: KEEP_BOTH, "2026-01-01/x/0": REPLACE},
    ):
        with pytest.raises(PlacementError):
            apply_placement(preview, choices, me)
    assert counts() == before


def test_double_submit_places_once(sp, me):
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    first = apply_placement(preview, {clash.key: REPLACE}, me)
    after = counts()

    assert apply_placement(preview, {clash.key: REPLACE}, me) == first
    # A form that posts the key back rebuilds the preview; the same key still places once.
    again = preview_placement(
        sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner", placement_key=first.placement_key
    )
    assert apply_placement(again, {c.key: KEEP_BOTH for c in again.clashes}, me) == first
    assert counts() == after
    assert PlanChange.objects.count() == 1


def test_apply_refuses_a_stale_preview(sp, me):
    preview = preview_placement(sp.household, sp.template, NEXT_SUNDAY)
    apply_placement(
        preview_placement(sp.household, quesadillas(sp), NEXT_SUNDAY, "dinner"), None, me
    )
    before = counts()
    with pytest.raises(StaleRevision):
        apply_placement(preview, None, me)
    assert counts() == before

    preview = preview_placement(sp.household, sp.template, WEEK_AFTER)
    apply_edit(sp.template, AddCookDay(3), sp.template.revision, me)
    before = counts()
    with pytest.raises(StaleRevision):
        apply_placement(preview, None, me)
    assert counts() == before

    recipe = quesadillas(sp).recipe
    preview = preview_placement(sp.household, recipe, WEEK_AFTER, "lunch")
    _version(sp, recipe=recipe, household=sp.household, number=2)
    with pytest.raises(StaleRevision):
        apply_placement(preview, None, me)
    assert counts() == before


def test_a_removed_old_meal_makes_replace_stale(sp, me):
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    remove_plan(sp.plan, me)
    with pytest.raises(StaleRevision):
        apply_placement(preview, {clash.key: REPLACE}, me)
    assert not PlanChange.objects.filter(source=ChangeSource.CALENDAR_CLASH).exists()


def test_preview_refuses_what_cannot_be_placed(sp):
    draft = PlanTemplate.objects.create(household=sp.household, days=1, is_draft=True)
    unfinished = _version(sp, slug="unfinished", sealed=False)
    cases = [
        ((sp.household, draft, NEXT_SUNDAY), "Save the plan"),
        ((sp.household, sp.template, NEXT_SUNDAY, "dinner"), "own meal slots"),
        ((sp.household, quesadillas(sp), NEXT_SUNDAY), "meal slot"),
        ((sp.household, quesadillas(sp), NEXT_SUNDAY, "brunch"), "meal slot"),
        ((sp.household, unfinished, NEXT_SUNDAY, "dinner"), "isn't finished"),
        ((sp.household, unfinished.recipe, NEXT_SUNDAY, "dinner"), "isn't finished"),
        ((sp.household, sp.template, datetime.datetime(2026, 12, 20)), "start date"),
        ((sp.household, sp.template, "2026-12-20"), "start date"),
    ]
    for args, message in cases:
        with pytest.raises(PlacementError, match=message):
            preview_placement(*args)
    with pytest.raises(TypeError):
        preview_placement(sp.household, sp.plan, NEXT_SUNDAY)


def test_another_households_template_recipe_or_plan_does_nothing(sp, me, stranger):
    their_template = PlanTemplate.objects.create(household=stranger, name="Theirs", days=1)
    their_recipe = Recipe.objects.create(
        owner=stranger, slug="their-recipe", kind="dish", provenance_source="original"
    )
    their_version = _version(sp, recipe=their_recipe, household=stranger)
    their_plan = MealPlan.objects.create(
        household=stranger, start_date=MONDAY, days=1, cook_dates=[MONDAY]
    )
    Meal.objects.create(
        plan=their_plan, recipe_version=sp.rice, date=MONDAY, slot="lunch", servings_override=1
    )
    before = counts()

    with pytest.raises(PlanTemplate.DoesNotExist):
        preview_placement(sp.household, their_template, NEXT_SUNDAY)
    with pytest.raises(RecipeVersion.DoesNotExist):
        preview_placement(sp.household, their_version, NEXT_SUNDAY, "dinner")
    with pytest.raises(Recipe.DoesNotExist):
        preview_placement(sp.household, their_version.recipe, NEXT_SUNDAY, "dinner")
    with pytest.raises(PlanTemplate.DoesNotExist):
        preview_placement(stranger, sp.template, NEXT_SUNDAY)
    for user in (stranger.owner, AnonymousUser(), None):
        actor = Actor(user, ChangeSource.MANUAL)
        with pytest.raises(MealPlan.DoesNotExist):
            remove_plan(sp.plan, actor)
        with pytest.raises(MealPlan.DoesNotExist):
            save_to_library(sp.plan, "Mine now", actor)
    assert counts() == before
    assert MealPlan.objects.get(pk=sp.plan.pk).state == PlanState.UPCOMING

    # Their meals on the same date and slot are not my clashes.
    preview = preview_placement(sp.household, quesadillas(sp), MONDAY, "lunch")
    assert [row.plan_id for clash in preview.clashes for row in clash.existing] == [sp.plan.pk]


def test_apply_rechecks_ownership(sp, me, stranger):
    preview = preview_placement(sp.household, sp.template, NEXT_SUNDAY)
    before = counts()
    # The household must be the actor's.
    with pytest.raises(Household.DoesNotExist):
        apply_placement(dataclasses.replace(preview, household=stranger), None, me)
    for user in (stranger.owner, AnonymousUser(), None):
        with pytest.raises(Household.DoesNotExist):
            apply_placement(preview, None, Actor(user, ChangeSource.MANUAL))
    with pytest.raises(PlanTemplate.DoesNotExist):
        theirs = Actor(stranger.owner, ChangeSource.MANUAL)
        apply_placement(dataclasses.replace(preview, household=stranger), None, theirs)
    PlanTemplate.objects.filter(pk=sp.template.pk).update(household=stranger)
    with pytest.raises(PlanTemplate.DoesNotExist):
        apply_placement(preview, None, me)
    assert counts() == before

    private = _version(sp, slug="soon-theirs", household=sp.household)
    preview = preview_placement(sp.household, private, NEXT_SUNDAY, "dinner")
    RecipeVersion.objects.filter(pk=private.pk).delete()
    with pytest.raises(RecipeVersion.DoesNotExist):
        apply_placement(preview, None, me)
    assert counts() == before


def test_remove_takes_the_plan_off_the_calendar(sp, me):
    meals = sp.plan.meals.count()
    sp.plan.shopping_items.update(checked=True)
    apply_edit(sp.plan, ChangeServings(sp.meals["rice_600"], 4), sp.plan.revision, me)

    removed = remove_plan(sp.plan, me)

    assert removed.state == PlanState.REMOVED == sp.plan.state
    assert sp.plan.revision == 3 == MealPlan.objects.get(pk=sp.plan.pk).revision
    assert not CookingBatch.objects.filter(plan=sp.plan).exists()
    assert not PrepTask.objects.filter(batch__plan=sp.plan).exists()
    assert not ShoppingItem.objects.filter(plan=sp.plan).exists()
    assert sp.plan.meals.count() == meals
    assert sp.plan.changes.count() == 2
    change = sp.plan.changes.order_by("-id").first()
    assert change.summary == "Removed from the calendar"
    assert (change.actor, change.source, change.run) == (sp.household.owner, "manual", None)
    with pytest.raises(EditError, match="removed"):
        apply_edit(sp.plan, ChangeServings(sp.meals["rice_600"], 6), sp.plan.revision, me)

    assert remove_plan(sp.plan, me).revision == 3  # already removed: nothing changes
    assert sp.plan.changes.count() == 2
    # Its dates are free again.
    assert preview_placement(sp.household, sp.template, SAMPLE_SUNDAY).clashes == ()


def test_save_to_library_copies_the_dated_plan(sp, me):
    plan = apply_placement(preview_placement(sp.household, sp.template, NEXT_SUNDAY), None, me)
    meal = plan.meals.get(date=NEXT_SUNDAY, slot="dinner")
    apply_edit(plan, ChangeServings(meal, 5), plan.revision, me)
    shape = dated_shape(plan)
    plan_before = snapshot(plan)

    saved = save_to_library(plan, "  Five-serving week ", me)

    assert saved.name == "Five-serving week" and saved.household == sp.household
    assert not (saved.is_hidden or saved.is_draft or saved.is_favorite)
    assert (saved.days, saved.revision) == (7, 1)
    assert template_shape(saved) == shape
    assert any(row[-1] == Decimal(5) for row in template_shape(saved)[1])
    assert snapshot(MealPlan.objects.get(pk=plan.pk)) == plan_before
    assert not saved.changes.exists()

    # Edits on either side stay apart.
    apply_edit(saved, AddCookDay(3), saved.revision, me)
    assert MealPlan.objects.get(pk=plan.pk).cook_dates == [NEXT_SUNDAY, NEXT_SUNDAY + 5 * DAY]
    apply_edit(plan, ChangeServings(meal, 2), plan.revision, me)
    assert saved.meals.get(day=0, slot="dinner").servings_override == Decimal(5)


def test_save_to_library_needs_a_name_and_a_live_plan(sp, me):
    before = counts()
    for name in ("", "   ", None, "x" * 121):
        with pytest.raises(EditError):
            save_to_library(sp.plan, name, me)
    remove_plan(sp.plan, me)
    after = counts()
    with pytest.raises(EditError, match="removed"):
        save_to_library(sp.plan, "Gone", me)
    assert counts() == after
    assert before[:4] == after[:4]


@pytest.mark.django_db(transaction=True)
def test_two_placements_into_one_slot_at_once_exactly_one_lands():
    sp = sample_plan()
    versions = [sp.versions["black-bean-quesadillas"], sp.versions["turkey-chili"]]
    previews = [preview_placement(sp.household, v, NEXT_SUNDAY, "dinner") for v in versions]
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    assert all(preview.clashes == () for preview in previews)
    barrier = threading.Barrier(len(previews))
    wins, stale = [], []

    def go(preview):
        try:
            barrier.wait()
            wins.append(apply_placement(preview, None, me))
        except StaleRevision:
            stale.append(preview)
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(preview,)) for preview in previews]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(wins) == 1 and len(stale) == 1
    assert Meal.objects.filter(date=NEXT_SUNDAY, slot="dinner").count() == 1


def _version(sp, slug=None, recipe=None, household=None, number=1, sealed=True):
    if recipe is None:
        recipe = Recipe.objects.create(slug=slug, kind="dish", provenance_source="original")
    title = slug or f"{recipe.slug} v{number}"
    version = RecipeVersion.objects.create(
        recipe=recipe,
        household=household,
        number=number,
        title=title,
        yield_amount=Decimal(2),
        yield_unit="count",
        storage_rule=sp.rice.storage_rule,
        content_hash=hash_content(title),
    )
    if sealed:
        version.seal()
    return version


def test_replace_and_remove_record_who_did_it(sp):
    owner = sp.household.owner
    run = GenerationRun.objects.create(
        household=sp.household, kind=RunKind.NEW_PLAN, week_start=SAMPLE_SUNDAY
    )
    callie = Actor(owner, ChangeSource.CALLIE, run=run)
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    plan = apply_placement(preview, {clash.key: REPLACE}, callie)

    change = PlanChange.objects.get(plan=sp.plan)
    assert (change.actor, change.source, change.run) == (owner, ChangeSource.CALENDAR_CLASH, run)
    old, new = "Chicken and vegetable rice bowl", "Black bean quesadillas"
    assert change.summary == f"Replaced {old} on Sun Dec 13 dinner with {new}"

    desk = Actor(owner, ChangeSource.CONNECTED_AGENT, agent="Desk agent")
    preview = preview_placement(sp.household, sp.versions["turkey-chili"], SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    apply_placement(preview, {clash.key: REPLACE}, desk)
    change = PlanChange.objects.get(plan=plan)
    assert change.source == ChangeSource.CALENDAR_CLASH and change.run is None
    assert change.summary.endswith("with Turkey chili")
    assert change.agent == "Desk agent"

    remove_plan(plan, desk)
    removed = plan.changes.order_by("-id").first()
    assert (removed.source, removed.agent) == (ChangeSource.CONNECTED_AGENT, "Desk agent")
    assert removed.summary == "Removed from the calendar"

    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=stranger, name="Other")
    theirs = GenerationRun.objects.create(
        household=household, kind=RunKind.NEW_PLAN, week_start=SAMPLE_SUNDAY
    )
    before = counts()
    with pytest.raises(ValidationError):
        remove_plan(sp.plan, Actor(owner, ChangeSource.CALLIE, run=theirs))
    assert counts() == before
    assert MealPlan.objects.get(pk=sp.plan.pk).state == PlanState.UPCOMING


def test_a_reused_key_never_returns_a_removed_or_different_plan(sp, me):
    preview = preview_placement(sp.household, sp.template, NEXT_SUNDAY)
    plan = apply_placement(preview, None, me)
    key = plan.placement_key
    before = counts()
    other_source = preview_placement(
        sp.household, quesadillas(sp), NEXT_SUNDAY, "dinner", placement_key=key
    )
    other_start = preview_placement(sp.household, sp.template, WEEK_AFTER, placement_key=key)
    for other in (other_source, other_start):
        with pytest.raises(PlacementError, match="another placement"):
            apply_placement(other, {c.key: KEEP_BOTH for c in other.clashes}, me)
    assert counts() == before

    recipe = preview_placement(sp.household, quesadillas(sp), WEEK_AFTER, "lunch")
    placed = apply_placement(recipe, None, me)
    as_dinner = preview_placement(
        sp.household, quesadillas(sp), WEEK_AFTER, "dinner", placement_key=recipe.placement_key
    )
    with pytest.raises(PlacementError, match="another placement"):
        apply_placement(as_dinner, None, me)
    assert apply_placement(recipe, None, me) == placed

    remove_plan(plan, me)
    with pytest.raises(PlacementError, match="removed"):
        apply_placement(preview, None, me)
