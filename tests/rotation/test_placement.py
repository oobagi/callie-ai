"""The daily rotation placement task (#42) on the sample plan (#69)."""

import datetime
import threading

import pytest
from django.db import connection
from procrastinate.contrib.django import app

from ai.models import GenerationRun
from planning.models import ChangeSource, Meal, MealPlan, PlanChange, PlanTemplate, TemplateMeal
from planning.services.edits import Actor
from planning.services.library import CALENDAR, saved_plans
from planning.services.placement import apply_placement, preview_placement
from planning.services.warnings import DIET, plan_warnings
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services import placement
from rotation.services.placement import INVALID_PLAN, UNEXPECTED, place_rotation_weeks
from rotation.tasks import place_rotation_weeks_job
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db

D = datetime.date
DAY = datetime.timedelta(days=1)
WEEK = datetime.timedelta(weeks=1)
STARTED = D(2026, 12, 21)  # the rotation's first week, after the sample plan's week
LA = "America/Los_Angeles"


def at(text):
    return datetime.datetime.fromisoformat(text).replace(tzinfo=datetime.UTC)


# Monday Dec 14 2026 just after midnight in Los Angeles (PST, UTC-8): week of Dec 21 is due.
MONDAY_LA = at("2026-12-14T08:30:00")


@pytest.fixture
def sp():
    sp = sample_plan()
    sp.household.timezone = LA
    sp.household.save(update_fields=["timezone"])
    return sp


def short_plan(sp, days=2):
    """A saved plan of `days` days with one quesadilla dinner on its first day."""
    template = PlanTemplate.objects.create(
        household=sp.household, name="Short", days=days, cook_days=[0]
    )
    meal = TemplateMeal.objects.create(
        template=template,
        recipe_version=sp.versions["black-bean-quesadillas"],
        day=0,
        slot="dinner",
        slot_index=0,
    )
    meal.eaters.set(sp.household.members.all())
    return template


def rotate(sp, *rows, started_on=STARTED, is_on=True):
    """Turn on a rotation with `rows`: saved plans, or a prompt string for a Callie row."""
    rotation = Rotation.objects.create(household=sp.household, is_on=is_on, started_on=started_on)
    for position, row in enumerate(rows):
        if isinstance(row, str):
            RotationEntry.objects.create(
                rotation=rotation, position=position, prompt=row, days=7, meals=["dinner"]
            )
        else:
            RotationEntry.objects.create(rotation=rotation, position=position, template=row)
    return rotation


def runs(rotation):
    return [
        (run.week_start, run.result, run.entry.position if run.entry else None)
        for run in rotation.runs.order_by("week_start")
    ]


def calendar():
    return (
        sorted(MealPlan.objects.values_list("pk", "state", "revision")),
        sorted(Meal.objects.values_list("pk", "plan_id", "date", "slot", "recipe_version_id")),
        PlanChange.objects.count(),
    )


def meal_shape(plan):
    return sorted(
        (
            (meal.date - plan.start_date).days,
            meal.slot,
            meal.slot_index,
            meal.recipe_version_id,
            tuple(sorted(meal.eaters.values_list("pk", flat=True))),
        )
        for meal in plan.meals.all()
    )


def template_shape(template):
    return sorted(
        (
            meal.day,
            meal.slot,
            meal.slot_index,
            meal.recipe_version_id,
            tuple(sorted(meal.eaters.values_list("pk", flat=True))),
        )
        for meal in template.meals.all()
    )


# Placing a week


def test_saved_plan_lands_as_it_is_starting_that_monday(sp):
    rotation = rotate(sp, sp.template)
    ai_runs = GenerationRun.objects.count()

    [run] = place_rotation_weeks(MONDAY_LA)

    assert (run.week_start, run.result, run.reason) == (STARTED, RunResult.PLACED, "")
    assert run.entry == rotation.entries.get() and not run.skipped
    plan = run.meal_plan
    assert plan.rotation_run == run
    assert (plan.start_date, plan.days, plan.source_template) == (STARTED, 7, sp.template)
    assert plan.cook_dates == [STARTED, STARTED + 5 * DAY]
    assert meal_shape(plan) == template_shape(sp.template)
    assert plan.batches.exists() and plan.shopping_items.exists()
    assert GenerationRun.objects.count() == ai_runs  # no AI calls


def test_a_short_plan_leaves_the_rest_of_the_week_open(sp):
    rotate(sp, short_plan(sp, days=2))
    [run] = place_rotation_weeks(MONDAY_LA)
    plan = run.meal_plan
    assert (plan.start_date, plan.end_date) == (STARTED, STARTED + DAY)
    assert not Meal.objects.filter(date__gt=STARTED + DAY).exists()


def test_running_twice_places_each_week_once(sp):
    rotation = rotate(sp, sp.template)
    assert len(place_rotation_weeks(MONDAY_LA)) == 1
    before = calendar()
    assert place_rotation_weeks(MONDAY_LA) == []
    assert place_rotation_weeks(MONDAY_LA + 3 * DAY) == []  # later the same week
    assert calendar() == before
    assert runs(rotation) == [(STARTED, RunResult.PLACED, 0)]


def test_each_day_places_only_next_mondays_week(sp):
    rotation = rotate(sp, sp.template, short_plan(sp))
    place_rotation_weeks(MONDAY_LA)
    place_rotation_weeks(MONDAY_LA + WEEK)
    assert runs(rotation) == [
        (STARTED, RunResult.PLACED, 0),
        (STARTED + WEEK, RunResult.PLACED, 1),
    ]
    assert MealPlan.objects.filter(start_date=STARTED + WEEK).get().source_template.name == "Short"


@pytest.mark.parametrize(
    ("tz", "now", "placed"),
    [
        # 23:59 Sunday Dec 13 in Los Angeles: the week of Dec 21 is 8 days out.
        (LA, "2026-12-14T07:59:00", False),
        # 00:00 Monday Dec 14 in Los Angeles: 7 days out.
        (LA, "2026-12-14T08:00:00", True),
        # The same instant is Monday afternoon in Auckland (UTC+13), Sunday night in LA.
        ("Pacific/Auckland", "2026-12-14T01:00:00", True),
        (LA, "2026-12-14T01:00:00", False),
        # 23:59 Sunday in Auckland is Sunday morning UTC.
        ("Pacific/Auckland", "2026-12-13T10:59:00", False),
        ("Pacific/Auckland", "2026-12-13T11:00:00", True),
        ("UTC", "2026-12-13T23:59:59", False),
        ("UTC", "2026-12-14T00:00:00", True),
    ],
)
def test_due_by_the_households_own_date(sp, tz, now, placed):
    sp.household.timezone = tz
    sp.household.save(update_fields=["timezone"])
    rotation = rotate(sp, sp.template)
    place_rotation_weeks(at(now))
    assert runs(rotation) == ([(STARTED, RunResult.PLACED, 0)] if placed else [])


def test_weeks_across_dst_and_the_new_year(sp):
    # Started Oct 26, 2026 (before US fall back). Week 10 is Jan 4, 2027: row 10 mod 3 = 1.
    rotation = rotate(
        sp, sp.template, short_plan(sp), short_plan(sp, days=3), started_on=D(2026, 10, 26)
    )
    RotationRun.objects.bulk_create(
        RotationRun(rotation=rotation, week_start=D(2026, 10, 26) + WEEK * k, result="skipped")
        for k in range(10)
    )
    # Mon Dec 28, 2026 00:30 PST.
    [run] = place_rotation_weeks(at("2026-12-28T08:30:00"))
    assert (run.week_start, run.entry.position) == (D(2027, 1, 4), 1)


# Left alone


@pytest.mark.parametrize("result", RunResult.values)
def test_a_week_with_any_run_is_left_alone(sp, result):
    rotation = rotate(sp, sp.template)
    ai_run = None
    if result == RunResult.DRAFT_WAITING:  # a waiting week with no AI run would fail (#43)
        ai_run = GenerationRun.objects.create(
            household=sp.household, kind="rotation", state="queued", week_start=STARTED
        )
    RotationRun.objects.create(
        rotation=rotation,
        week_start=STARTED,
        skipped=result == RunResult.SKIPPED,
        result=result,
        generation_run=ai_run,
    )
    before = calendar()
    assert place_rotation_weeks(MONDAY_LA) == []
    assert calendar() == before
    assert rotation.runs.get().result == result


def test_a_rotation_that_is_off_places_nothing(sp):
    rotation = rotate(sp, sp.template, is_on=False)
    before = calendar()
    assert place_rotation_weeks(MONDAY_LA) == []
    assert place_rotation_weeks(MONDAY_LA + 5 * WEEK) == []
    assert calendar() == before and not rotation.runs.exists()


def test_a_rotation_without_rows_places_nothing(sp):
    rotation = rotate(sp)
    assert place_rotation_weeks(MONDAY_LA) == []
    assert not rotation.runs.exists()


def test_callie_rows_start_a_draft_instead_of_placing(sp):
    rotation = rotate(sp, "Easy dinners", sp.template)
    before = calendar()
    # Week of Dec 21 is the Callie row: a draft, nothing on the calendar. Dec 28 is the saved plan.
    [draft] = place_rotation_weeks(MONDAY_LA)
    assert draft.result == RunResult.DRAFT_WAITING
    assert calendar() == before
    [run] = place_rotation_weeks(MONDAY_LA + WEEK)
    assert runs(rotation)[1] == (STARTED + WEEK, RunResult.PLACED, 1)
    assert run.meal_plan.start_date == STARTED + WEEK
    # A missed Callie week is skipped like any other.
    place_rotation_weeks(MONDAY_LA + 3 * WEEK)
    assert runs(rotation)[2] == (STARTED + 2 * WEEK, RunResult.SKIPPED, 0)


# Clashes, warnings, failures


def test_clashes_keep_both(sp):
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    existing = apply_placement(preview_placement(sp.household, sp.template, STARTED), None, me)
    rotate(sp, sp.template)

    [run] = place_rotation_weeks(MONDAY_LA)

    assert run.result == RunResult.PLACED
    assert meal_shape(existing) == template_shape(sp.template)  # nothing replaced
    assert meal_shape(run.meal_plan) == template_shape(sp.template)
    clash = Meal.objects.filter(date=STARTED, slot="dinner", slot_index=0)
    assert set(clash.values_list("plan_id", flat=True)) == {existing.pk, run.meal_plan_id}
    assert not PlanChange.objects.filter(plan=existing).exists()


def test_meals_that_break_current_restrictions_get_a_diet_warning(sp):
    sp.household.allergens = [{"name": "Milk", "custom": False}]
    sp.household.save(update_fields=["allergens"])
    rotate(sp, sp.template)

    [run] = place_rotation_weeks(MONDAY_LA)

    assert run.result == RunResult.PLACED
    diet = [w for w in plan_warnings(run.meal_plan) if w.kind == DIET]
    assert diet and diet[0].message == (
        "Tue Dec 22 dinner: Black bean quesadillas has milk, which your household can't have."
    )


def test_a_plan_that_cant_be_placed_fails_and_leaves_the_calendar(sp):
    rotation = rotate(sp, sp.template)
    PlanTemplate.objects.filter(pk=sp.template.pk).update(is_draft=True)
    before = calendar()

    [run] = place_rotation_weeks(MONDAY_LA)

    assert (run.result, run.reason, run.meal_plan) == (
        RunResult.FAILED,
        "Save the plan before placing it.",
        None,
    )
    assert calendar() == before
    # A failed week stays failed: the next run leaves it for Try again (#44).
    PlanTemplate.objects.filter(pk=sp.template.pk).update(is_draft=False)
    assert place_rotation_weeks(MONDAY_LA + DAY) == []
    assert runs(rotation) == [(STARTED, RunResult.FAILED, 0)]


def test_a_plan_with_errors_fails_with_a_plain_reason(sp):
    rotate(sp, sp.template)
    # A meal with no eaters is a plan error: it has no servings to cook.
    TemplateMeal.objects.create(
        template=sp.template,
        recipe_version=sp.versions["black-bean-quesadillas"],
        day=2,
        slot="breakfast",
        slot_index=1,
    )
    before = calendar()
    [run] = place_rotation_weeks(MONDAY_LA)
    assert (run.result, run.reason) == (RunResult.FAILED, INVALID_PLAN)
    assert calendar() == before


def test_an_error_halfway_rolls_the_placement_back(sp, monkeypatch):
    rotate(sp, sp.template)
    before = calendar()
    batches = sp.plan.batches.count()

    def boom(plan):
        raise RuntimeError("shopping broke")

    # Fails after the dated plan, meals, batches, and prep exist.
    monkeypatch.setattr("planning.services.placement.rebuild_shopping", boom)
    [run] = place_rotation_weeks(MONDAY_LA)

    assert (run.result, run.reason, run.meal_plan) == (RunResult.FAILED, UNEXPECTED, None)
    assert calendar() == before
    assert sp.plan.batches.count() == batches


def test_one_households_error_doesnt_stop_the_others(sp, monkeypatch):
    rotation = rotate(sp, sp.template)
    real = placement.place_due_weeks
    calls = []

    def flaky(rot, today):
        calls.append(rot.pk)
        if len(calls) == 1:
            raise RuntimeError("lost the lock")
        return real(rot, today)

    monkeypatch.setattr(placement, "place_due_weeks", flaky)
    assert place_rotation_weeks(MONDAY_LA) == []
    assert len(place_rotation_weeks(MONDAY_LA)) == 1
    assert runs(rotation) == [(STARTED, RunResult.PLACED, 0)]


# Downtime


def test_weeks_that_started_without_a_run_are_skipped(sp):
    a, b = sp.template, short_plan(sp)
    rotation = rotate(sp, a, b, started_on=D(2026, 11, 23))
    RotationRun.objects.create(rotation=rotation, week_start=D(2026, 11, 30), result="placed")
    before = calendar()

    # Wednesday Dec 9 in Los Angeles, after two weeks of downtime.
    made = place_rotation_weeks(at("2026-12-09T20:00:00"))

    assert runs(rotation) == [
        (D(2026, 11, 23), RunResult.SKIPPED, 0),
        (D(2026, 11, 30), RunResult.PLACED, None),  # left alone
        (D(2026, 12, 7), RunResult.SKIPPED, 0),  # this week: already started
        (D(2026, 12, 14), RunResult.PLACED, 1),  # next week: placed from today on
    ]
    assert len(made) == 3
    assert not any(run.skipped for run in made)  # skipped is the user's choice
    assert MealPlan.objects.count() == len(before[0]) + 1
    assert MealPlan.objects.filter(start_date=D(2026, 12, 14), source_template=b).exists()


def test_turning_back_on_skips_the_weeks_it_was_off(sp):
    rotation = rotate(sp, sp.template)
    place_rotation_weeks(MONDAY_LA)
    rotation.is_on = False
    rotation.save()
    place_rotation_weeks(MONDAY_LA + WEEK)
    place_rotation_weeks(MONDAY_LA + 2 * WEEK)
    rotation.is_on = True
    rotation.save()

    place_rotation_weeks(MONDAY_LA + 2 * WEEK + 2 * DAY)

    assert runs(rotation) == [
        (STARTED, RunResult.PLACED, 0),
        (STARTED + WEEK, RunResult.SKIPPED, 0),
        (STARTED + 2 * WEEK, RunResult.PLACED, 0),
    ]


# Library and the worker


def test_saved_plans_show_the_placed_week_as_next_use(sp):
    rotate(sp, short_plan(sp))
    place_rotation_weeks(MONDAY_LA)
    cards = saved_plans(sp.household, today=D(2026, 12, 14))
    [card] = [c for c in cards if c.template.name == "Short"]
    assert (card.next_use.where, card.next_use.start) == (CALENDAR, STARTED)
    assert card.next_use.plan.rotation_run.week_start == STARTED


def test_task_is_periodic():
    tasks = app.periodic_registry.periodic_tasks.values()
    periodic = next(t for t in tasks if t.task.name == "rotation.place_weeks")
    assert periodic.cron == "7 * * * *"
    assert periodic.task.queueing_lock == "place_rotation_weeks"
    assert periodic.task.lock == "place_rotation_weeks"


@pytest.mark.django_db(transaction=True)
def test_task_places_weeks(monkeypatch):
    sp = sample_plan()
    sp.household.timezone = LA
    sp.household.save(update_fields=["timezone"])
    rotation = rotate(sp, sp.template)
    monkeypatch.setattr("django.utils.timezone.now", lambda: MONDAY_LA)
    place_rotation_weeks_job(timestamp=0)
    assert runs(rotation) == [(STARTED, RunResult.PLACED, 0)]


@pytest.mark.django_db(transaction=True)
def test_two_runs_at_once_place_the_week_once():
    sp = sample_plan()
    sp.household.timezone = LA
    sp.household.save(update_fields=["timezone"])
    rotation = rotate(sp, sp.template)
    barrier = threading.Barrier(2)
    made = []

    def go():
        try:
            barrier.wait()
            made.extend(place_rotation_weeks(MONDAY_LA))
        finally:
            connection.close()

    threads = [threading.Thread(target=go) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(made) == 1
    assert runs(rotation) == [(STARTED, RunResult.PLACED, 0)]
    assert MealPlan.objects.filter(start_date=STARTED).count() == 1
