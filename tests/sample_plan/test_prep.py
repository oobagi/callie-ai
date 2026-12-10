"""Prep tasks, ordering, time totals, and freezing (#54) on the sample plan (#69)."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.http import Http404

from accounts.models import Household
from catalog.models import PrepStep, Recipe, RecipeVersion, hash_content
from planning.models import BatchState, CookingBatch, Meal, PrepKind, PrepTask
from planning.services.batches import PlanValidationError, PlanView
from planning.services.prep import (
    _step_order,
    compute_prep,
    rebuild_prep,
    set_prep_check,
)
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

TUESDAY = SAMPLE_SUNDAY + datetime.timedelta(days=2)
WEDNESDAY = SAMPLE_SUNDAY + datetime.timedelta(days=3)


@pytest.fixture
def sp():
    return sample_plan()


def slug(item):
    return item.batch.recipe_version.recipe.slug.removeprefix("sample-")


def steps(day):
    return [(slug(item), item.step.key) for item in day.tasks if item.kind == PrepKind.STEP]


def thaws(day):
    return [item.meal.row for item in day.tasks if item.kind == PrepKind.THAW]


def task(sp, recipe, key, cook_date=SAMPLE_SUNDAY):
    return PrepTask.objects.get(
        batch__plan=sp.plan,
        batch__cook_date=cook_date,
        step__key=key,
        step__version=sp.versions[recipe],
    )


def test_days_include_thaw_only_dates(sp):
    days = rebuild_prep(sp.plan)
    assert list(days) == [SAMPLE_SUNDAY, TUESDAY, WEDNESDAY, SAMPLE_FRIDAY]
    # Lentil soup (Wed) thaws Tue and sesame chicken (Thu) thaws Wed; neither is a cook day.
    assert thaws(days[TUESDAY]) == [sp.meals["past_freezer"]]
    assert thaws(days[WEDNESDAY]) == [sp.meals["freezes"]]
    assert steps(days[TUESDAY]) == steps(days[WEDNESDAY]) == []
    assert sorted(steps(days[SAMPLE_FRIDAY])) == [
        ("turkey-chili", "brown"),
        ("turkey-chili", "simmer"),
        ("yogurt-parfait", "layer"),
    ]


def test_two_meals_freeze_only_where_the_rule_allows(sp):
    rebuild_prep(sp.plan)
    frozen = set(Meal.objects.filter(is_frozen=True))
    # Lentil soup is past its freezer days too; it is frozen anyway and #55 warns.
    assert frozen == {sp.meals["freezes"], sp.meals["past_freezer"]}
    assert not sp.meals["cannot_freeze"].recipe_version.storage_rule.can_freeze
    thaw_rows = PrepTask.objects.filter(kind=PrepKind.THAW).select_related("meal", "batch")
    assert {(t.meal, t.batch.cook_date) for t in thaw_rows} == {
        (sp.meals["freezes"], SAMPLE_SUNDAY),
        (sp.meals["past_freezer"], SAMPLE_SUNDAY),
    }
    for thaw in thaw_rows:
        assert thaw.batch.recipe_version == thaw.meal.recipe_version


def test_shared_rice_appears_once_before_the_bowls_it_feeds(sp):
    sunday = steps(rebuild_prep(sp.plan)[SAMPLE_SUNDAY])
    assert [s for s in sunday if s[0] == "steamed-rice"] == [
        ("steamed-rice", "rinse"),
        ("steamed-rice", "simmer"),
    ]
    rice_done = sunday.index(("steamed-rice", "simmer"))
    for bowl in ("chicken-rice-bowl", "sesame-tofu-rice-bowl"):
        assert min(i for i, s in enumerate(sunday) if s[0] == bowl) > rice_done
    assert len(sunday) == len(set(sunday))


def test_steps_come_before_dependent_steps_and_supplied_meals(sp):
    rebuild_prep(sp.plan)
    days = compute_prep(PlanView.from_plan(sp.plan))
    order = [item for day in days.values() for item in day.tasks]
    position = {(item.batch, item.step.pk): i for i, item in enumerate(order) if item.step}
    for i, item in enumerate(order):
        if item.kind == PrepKind.THAW:
            assert item.day == item.meal.day - datetime.timedelta(days=1)
            assert item.day > item.batch.cook_day
            continue
        # After its own earlier steps.
        for need in item.step.after.all():
            assert position[(item.batch, need.pk)] < i
        # After every step of the batches that supply it.
        for (supplier, _), p in position.items():
            if any(a.consumer is item.batch for a in supplier.allocations):
                assert p < i
        # Before every meal it feeds.
        for allocation in item.batch.allocations:
            if allocation.meal is not None:
                assert item.day <= allocation.meal.day


def test_day_totals_add_up_step_minutes(sp):
    days = rebuild_prep(sp.plan)
    for date, day in days.items():
        rows = PrepStep.objects.filter(
            version__batches__plan=sp.plan, version__batches__cook_date=date
        )
        assert day.active_min == sum(r.active_minutes for r in rows)
        assert day.hands_off_min == sum(r.hands_off_minutes for r in rows)
    assert (days[SAMPLE_FRIDAY].active_min, days[SAMPLE_FRIDAY].hands_off_min) == (20, 30)
    assert (days[TUESDAY].active_min, days[TUESDAY].hands_off_min) == (0, 0)


def test_rebuild_keeps_checks_and_rows_by_identity(sp):
    rebuild_prep(sp.plan)
    rinse = task(sp, "steamed-rice", "rinse")
    thaw = PrepTask.objects.get(kind=PrepKind.THAW, meal=sp.meals["freezes"])
    set_prep_check(rinse, True, sp.household.owner)
    set_prep_check(thaw, True, sp.household.owner)
    before = set(PrepTask.objects.values_list("pk", flat=True))

    # Max skips Monday's tofu bowl: amounts change, tasks don't.
    sp.meals["rice_400"].eaters.remove(sp.members["max"])
    days = rebuild_prep(sp.plan)
    assert set(PrepTask.objects.values_list("pk", flat=True)) == before
    rinse.refresh_from_db()
    thaw.refresh_from_db()
    assert rinse.checked and thaw.checked
    checked = [item for day in days.values() for item in day.tasks if item.checked]
    assert {item.task for item in checked} == {rinse, thaw}
    assert sp.rice_batch().state == BatchState.IN_PROGRESS


def test_freezing_is_recomputed_on_rebuild(sp):
    rebuild_prep(sp.plan)
    thaw = PrepTask.objects.get(kind=PrepKind.THAW, meal=sp.meals["freezes"])
    set_prep_check(thaw, True, sp.household.owner)

    # A Wednesday cook day brings both late meals inside their fridge life.
    sp.plan.cook_dates = [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]
    sp.plan.save(update_fields=["cook_dates"])
    days = rebuild_prep(sp.plan)
    assert not Meal.objects.filter(is_frozen=True).exists()
    assert not PrepTask.objects.filter(kind=PrepKind.THAW).exists()
    assert list(days) == [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]

    # Back to two cook days: the thaw tasks return, unchecked.
    sp.plan.cook_dates = [SAMPLE_SUNDAY, SAMPLE_FRIDAY]
    sp.plan.save(update_fields=["cook_dates"])
    rebuild_prep(sp.plan)
    assert set(Meal.objects.filter(is_frozen=True)) == {
        sp.meals["freezes"],
        sp.meals["past_freezer"],
    }
    assert not PrepTask.objects.filter(kind=PrepKind.THAW, checked=True).exists()


def test_batch_state_follows_step_checks(sp):
    rebuild_prep(sp.plan)
    owner = sp.household.owner
    rinse, simmer = task(sp, "steamed-rice", "rinse"), task(sp, "steamed-rice", "simmer")
    assert sp.rice_batch().state == BatchState.NOT_STARTED
    set_prep_check(rinse, True, owner)
    assert sp.rice_batch().state == BatchState.IN_PROGRESS
    set_prep_check(simmer, True, owner)
    assert sp.rice_batch().state == BatchState.DONE
    rebuild_prep(sp.plan)
    assert sp.rice_batch().state == BatchState.DONE
    set_prep_check(rinse, False, owner)
    set_prep_check(simmer, False, owner)
    assert sp.rice_batch().state == BatchState.NOT_STARTED

    # A thaw check doesn't change the cooked batch's state.
    chicken = CookingBatch.objects.get(recipe_version=sp.meals["freezes"].recipe_version)
    set_prep_check(PrepTask.objects.get(kind=PrepKind.THAW, batch=chicken), True, owner)
    chicken.refresh_from_db()
    assert chicken.state == BatchState.NOT_STARTED


def test_set_prep_check_is_household_scoped(sp):
    rebuild_prep(sp.plan)
    rinse = task(sp, "steamed-rice", "rinse")
    stranger = get_user_model().objects.create_user(username="other", email="other@example.com")
    Household.objects.create(owner=stranger, name="Other")
    for actor in (stranger, AnonymousUser(), None):
        with pytest.raises(Http404):
            set_prep_check(rinse, True, actor)
    rinse.refresh_from_db()
    assert not rinse.checked

    # Anything with a `user`, like #19's Actor, works too.
    class Actor:
        user = sp.household.owner

    assert set_prep_check(rinse, True, Actor()).checked


def test_a_removed_task_is_a_404(sp):
    rebuild_prep(sp.plan)
    thaw = PrepTask.objects.get(kind=PrepKind.THAW, meal=sp.meals["freezes"])
    sp.plan.cook_dates = [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]
    sp.plan.save(update_fields=["cook_dates"])
    rebuild_prep(sp.plan)
    with pytest.raises(Http404):
        set_prep_check(thaw, True, sp.household.owner)


def test_saved_plan_and_draft_compute_on_relative_days(sp):
    dated = rebuild_prep(sp.plan)
    PrepTask.objects.all().delete()
    for is_draft in (False, True):
        sp.template.is_draft = is_draft
        sp.template.save(update_fields=["is_draft"])
        days = compute_prep(PlanView.of(sp.template))
        assert list(days) == [0, 2, 3, 5]
        for date, day in zip(dated.values(), days.values(), strict=True):
            assert steps(date) == steps(day)
            assert (date.active_min, date.hands_off_min) == (day.active_min, day.hands_off_min)
        assert [item.meal.row.day for item in days[2].tasks] == [3]
        assert not any(item.task for day in days.values() for item in day.tasks)
    assert not PrepTask.objects.exists()


def test_compute_prep_saves_nothing_for_a_dated_plan(sp):
    days = compute_prep(PlanView.from_plan(sp.plan))
    assert list(days) == [SAMPLE_SUNDAY, TUESDAY, WEDNESDAY, SAMPLE_FRIDAY]
    assert not CookingBatch.objects.exists()
    assert not PrepTask.objects.exists()
    assert not Meal.objects.filter(is_frozen=True).exists()


def test_compute_prep_shows_saved_checks(sp):
    rebuild_prep(sp.plan)
    set_prep_check(task(sp, "turkey-chili", "brown", SAMPLE_FRIDAY), True, sp.household.owner)
    days = compute_prep(PlanView.from_plan(sp.plan))
    assert all(item.task is not None for day in days.values() for item in day.tasks)
    assert [(slug(i), i.step.key) for i in days[SAMPLE_FRIDAY].tasks if i.checked] == [
        ("turkey-chili", "brown")
    ]


def test_plan_errors_change_nothing(sp):
    rebuild_prep(sp.plan)
    tasks = PrepTask.objects.count()
    sp.meals["rice_400"].eaters.clear()
    with pytest.raises(PlanValidationError):
        rebuild_prep(sp.plan)
    assert PrepTask.objects.count() == tasks
    assert Meal.objects.filter(is_frozen=True).count() == 2


def test_steps_follow_dependencies_before_position(sp):
    recipe = Recipe.objects.create(slug="out-of-order", kind="dish", provenance_source="original")
    version = RecipeVersion.objects.create(
        recipe=recipe,
        number=1,
        title="Out of order",
        yield_amount=Decimal(2),
        yield_unit="count",
        storage_rule=sp.rice.storage_rule,
        content_hash=hash_content("out-of-order"),
    )
    first, second, third = (
        PrepStep.objects.create(version=version, key=key, position=i, text=key)
        for i, key in enumerate(("serve", "chop", "cook"), start=1)
    )
    first.after.add(third)
    third.after.add(second)
    order = _step_order(list(version.steps.prefetch_related("after")))
    assert [s.key for s in order] == ["chop", "cook", "serve"]


def test_query_counts_stay_bounded(sp, django_assert_max_num_queries):
    # Batches (#16), then the view, graph, storage rules, steps, and task writes again.
    with django_assert_max_num_queries(9):
        compute_prep(PlanView.of(sp.template))
    with django_assert_max_num_queries(29):
        rebuild_prep(sp.plan)
    with django_assert_max_num_queries(26):
        rebuild_prep(sp.plan)
    with django_assert_max_num_queries(10):
        compute_prep(PlanView.from_plan(sp.plan))
    rinse, owner = task(sp, "steamed-rice", "rinse"), sp.household.owner
    with django_assert_max_num_queries(6):
        set_prep_check(rinse, True, owner)
