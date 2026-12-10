"""Skip, on/off, and rotation edits (#44) on the sample plan (#69)."""

import datetime
import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from accounts.models import Household
from planning.models import (
    MealPlan,
    PlanChange,
    PlanState,
    PlanTemplate,
    PrepTask,
    TemplateMeal,
)
from planning.services.edits import Actor, EditError
from planning.services.library import InRotation, archive_template, saved_plans
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.edits import (
    PLACE_LATER,
    OnPlanner,
    add_to_rotation,
    move_entry,
    remove_entry,
    retry_week,
    skip_week,
    turn_off,
    turn_on,
    unskip_week,
)
from rotation.services.placement import place_due_weeks, place_rotation_weeks
from rotation.services.weeks import entry_for_week, row_weeks
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db

D = datetime.date
DAY = datetime.timedelta(days=1)
WEEK = datetime.timedelta(weeks=1)
STARTED = D(2026, 12, 21)  # the rotation's first week, after the sample plan's week
DUE = D(2026, 12, 14)  # Monday: the week of Dec 21 is due
EARLY = D(2026, 12, 9)  # Wednesday: the week of Dec 21 isn't due yet
LA = "America/Los_Angeles"


def at(text):
    return datetime.datetime.fromisoformat(text).replace(tzinfo=datetime.UTC)


@pytest.fixture
def sp():
    sp = sample_plan()
    sp.household.timezone = LA
    sp.household.save(update_fields=["timezone"])
    return sp


def saved(sp, name):
    """A copy of the sample saved plan named `name`."""
    from planning.services.library import duplicate_template, rename_template

    actor = Actor(sp.household.owner, "manual")
    return rename_template(duplicate_template(sp.template, actor), name, actor)


def rotate(sp, *templates, started_on=STARTED, is_on=True):
    rotation = Rotation.objects.create(household=sp.household, is_on=is_on, started_on=started_on)
    for position, template in enumerate(templates):
        RotationEntry.objects.create(rotation=rotation, position=position, template=template)
    return rotation


def runs(rotation):
    return [
        (run.week_start, run.result, run.skipped, run.entry.template.name if run.entry else None)
        for run in rotation.runs.order_by("week_start").select_related("entry__template")
    ]


def order(rotation):
    return [(e.position, e.template.name) for e in rotation.entries.select_related("template")]


def live_plans(start):
    return MealPlan.objects.filter(start_date=start).exclude(state=PlanState.REMOVED)


# Skip and Don't skip


def test_a_skipped_week_stays_skipped_on_rerun(sp):
    rotation = rotate(sp, sp.template)
    run = skip_week(rotation, STARTED, today=EARLY)
    assert (run.skipped, run.result, run.entry.template) == (True, RunResult.SKIPPED, sp.template)

    assert place_due_weeks(rotation, DUE) == []
    assert place_rotation_weeks(at("2026-12-15T20:00:00")) == []
    assert runs(rotation) == [(STARTED, RunResult.SKIPPED, True, sp.template.name)]
    assert not live_plans(STARTED).exists()
    # The next week still uses its row: skipped weeks count.
    [placed] = place_due_weeks(rotation, DUE + WEEK)
    assert (placed.week_start, placed.result) == (STARTED + WEEK, RunResult.PLACED)


def test_skipping_twice_does_nothing(sp):
    rotation = rotate(sp, sp.template)
    first = skip_week(rotation, STARTED, today=EARLY)
    assert skip_week(rotation, STARTED, today=EARLY) == first
    assert rotation.runs.count() == 1


def test_skipping_a_week_on_the_planner_asks_first(sp):
    rotation = rotate(sp, sp.template)
    [placed] = place_due_weeks(rotation, DUE)
    plan = placed.meal_plan
    changes = PlanChange.objects.count()

    with pytest.raises(OnPlanner) as asked:
        skip_week(rotation, STARTED, today=DUE)
    assert asked.value.plan == plan
    assert "comes off your planner" in str(asked.value)
    plan.refresh_from_db()
    assert plan.state == PlanState.UPCOMING and PlanChange.objects.count() == changes

    run = skip_week(rotation, STARTED, confirm=True, today=DUE)
    plan.refresh_from_db()
    assert plan.state == PlanState.REMOVED
    assert not plan.batches.exists() and not plan.shopping_items.exists()
    assert PlanChange.objects.filter(plan=plan, summary="Removed from the calendar").exists()
    assert (run.pk, run.skipped, run.result, run.meal_plan) == (
        placed.pk,
        True,
        RunResult.SKIPPED,
        plan,  # kept, so Don't skip can put it back
    )
    assert place_due_weeks(rotation, DUE + DAY) == []  # stays skipped


def test_skipping_this_week_removes_its_plan(sp):
    rotation = rotate(sp, sp.template)
    [placed] = place_due_weeks(rotation, DUE)
    run = skip_week(rotation, STARTED, confirm=True, today=STARTED + 3 * DAY)
    assert run.skipped and not live_plans(STARTED).exists()
    placed.meal_plan.refresh_from_db()
    assert placed.meal_plan.state == PlanState.REMOVED


def test_skipping_a_failed_week_clears_its_reason(sp):
    rotation = rotate(sp, sp.template)
    RotationRun.objects.create(
        rotation=rotation, week_start=STARTED, result=RunResult.FAILED, reason="Broke."
    )
    run = skip_week(rotation, STARTED, today=DUE)
    assert (run.result, run.reason, run.skipped) == (RunResult.SKIPPED, "", True)


@pytest.mark.parametrize(
    ("week", "message"),
    [
        (STARTED - WEEK, "The rotation hadn't started that week."),
        (STARTED + 2 * DAY, "Rotation weeks start on Monday."),
    ],
)
def test_weeks_that_cant_be_skipped(sp, week, message):
    rotation = rotate(sp, sp.template)
    with pytest.raises(EditError, match=message):
        skip_week(rotation, week, today=EARLY)
    assert not rotation.runs.exists()


def test_a_rotation_never_turned_on_cant_skip(sp):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    with pytest.raises(EditError, match="Turn on your rotation"):
        skip_week(rotation, STARTED, today=EARLY)
    assert not rotation.runs.exists()


def test_a_week_that_ended_cant_be_skipped(sp):
    rotation = rotate(sp, sp.template)
    with pytest.raises(EditError, match="That week is over."):
        skip_week(rotation, STARTED, today=STARTED + WEEK)


def test_dont_skip_lets_the_week_land_as_usual(sp):
    rotation = rotate(sp, sp.template)
    skip_week(rotation, STARTED, today=EARLY)

    assert unskip_week(rotation, STARTED, today=EARLY) == []  # not due yet
    assert not rotation.runs.exists()  # the skip run is gone, so the task places it

    [run] = place_rotation_weeks(at("2026-12-14T08:30:00"))
    assert (run.week_start, run.result) == (STARTED, RunResult.PLACED)
    assert live_plans(STARTED).count() == 1


def test_dont_skip_on_a_due_week_lands_it_right_away(sp):
    rotation = rotate(sp, sp.template)
    skip_week(rotation, STARTED, today=EARLY)

    [run] = unskip_week(rotation, STARTED, today=DUE + DAY)

    assert (run.week_start, run.result, run.skipped) == (STARTED, RunResult.PLACED, False)
    assert live_plans(STARTED).count() == 1


def _edited_and_skipped(sp, rotation, today):
    """Place the week, edit its plan (drop one meal), then skip it off the planner."""
    from planning.services.edits import DeleteMeal, apply_edit

    [placed] = place_due_weeks(rotation, DUE)
    plan = placed.meal_plan
    dropped = plan.meals.order_by("date", "slot").first()
    apply_edit(plan, DeleteMeal(dropped), plan.revision, Actor(sp.household.owner, "manual"))
    plan.refresh_from_db()
    meals = sorted(plan.meals.values_list("pk", flat=True))
    skip_week(rotation, STARTED, confirm=True, today=today)
    return plan, meals


def test_dont_skip_puts_back_the_same_plan_with_its_edits(sp):
    rotation = rotate(sp, sp.template)
    plan, meals = _edited_and_skipped(sp, rotation, DUE)
    batches, items = plan.batches.count(), plan.shopping_items.count()
    assert (batches, items) == (0, 0)

    [run] = unskip_week(rotation, STARTED, today=DUE + DAY)

    plan.refresh_from_db()
    assert (run.result, run.skipped, run.meal_plan) == (RunResult.PLACED, False, plan)
    assert plan.state == PlanState.UPCOMING
    assert sorted(plan.meals.values_list("pk", flat=True)) == meals  # the edit stays
    assert plan.batches.exists() and plan.shopping_items.exists()
    assert PrepTask.objects.filter(batch__plan=plan).exists()
    assert list(live_plans(STARTED)) == [plan]  # no second copy
    assert not PlanChange.objects.filter(plan=plan, summary="Removed from the calendar").exists()
    assert place_due_weeks(rotation, DUE + DAY) == []


def test_dont_skip_puts_back_a_plan_in_a_week_that_started(sp):
    rotation = rotate(sp, sp.template)
    today = STARTED + 3 * DAY
    plan, meals = _edited_and_skipped(sp, rotation, today)

    [run] = unskip_week(rotation, STARTED, today=today)

    plan.refresh_from_db()
    assert (run.result, plan.state, plan.start_date) == (RunResult.PLACED, "upcoming", STARTED)
    assert sorted(plan.meals.values_list("pk", flat=True)) == meals  # past days come back too


def test_dont_skip_cant_put_back_a_plan_after_its_week_ended(sp):
    rotation = rotate(sp, sp.template)
    plan, _ = _edited_and_skipped(sp, rotation, DUE)
    with pytest.raises(EditError, match="That week is over."):
        unskip_week(rotation, STARTED, today=STARTED + WEEK)
    plan.refresh_from_db()
    assert plan.state == PlanState.REMOVED


def test_dont_skip_on_a_week_that_started_keeps_it_skipped(sp):
    rotation = rotate(sp, sp.template)
    skip_week(rotation, STARTED, today=DUE)
    with pytest.raises(EditError, match="stays skipped"):
        unskip_week(rotation, STARTED, today=STARTED)
    assert runs(rotation) == [(STARTED, RunResult.SKIPPED, True, sp.template.name)]


def test_dont_skip_leaves_a_missed_week_alone(sp):
    rotation = rotate(sp, sp.template)
    RotationRun.objects.create(rotation=rotation, week_start=STARTED, result=RunResult.SKIPPED)
    assert unskip_week(rotation, STARTED, today=EARLY) == []
    assert rotation.runs.count() == 1


# Try again


def test_try_again_reruns_a_failed_week(sp):
    rotation = rotate(sp, sp.template)
    PlanTemplate.objects.filter(pk=sp.template.pk).update(is_draft=True)
    [failed] = place_due_weeks(rotation, DUE)
    assert failed.result == RunResult.FAILED
    assert place_due_weeks(rotation, DUE + DAY) == []  # final until Try again

    PlanTemplate.objects.filter(pk=sp.template.pk).update(is_draft=False)
    [run] = retry_week(rotation, STARTED, today=DUE + DAY)

    assert (run.week_start, run.result, run.reason) == (STARTED, RunResult.PLACED, "")
    assert not RotationRun.objects.filter(pk=failed.pk).exists()


def test_try_again_that_fails_again_records_the_new_failure(sp):
    rotation = rotate(sp, sp.template)
    PlanTemplate.objects.filter(pk=sp.template.pk).update(is_draft=True)
    place_due_weeks(rotation, DUE)
    [run] = retry_week(rotation, STARTED, today=DUE)
    assert run.result == RunResult.FAILED
    assert rotation.runs.count() == 1


def test_only_a_failed_week_that_hasnt_started_can_be_tried_again(sp):
    rotation = rotate(sp, sp.template)
    place_due_weeks(rotation, DUE)
    with pytest.raises(EditError, match="Only a week that failed"):
        retry_week(rotation, STARTED, today=DUE)
    RotationRun.objects.filter(rotation=rotation).update(result=RunResult.FAILED, meal_plan=None)
    with pytest.raises(EditError, match="has started"):
        retry_week(rotation, STARTED, today=STARTED)
    assert retry_week(rotation, STARTED + WEEK, today=DUE) == []  # no run: nothing to do


# On and off


def test_off_places_nothing_new(sp):
    rotation = rotate(sp, sp.template)
    [placed] = place_due_weeks(rotation, DUE)
    turn_off(rotation)
    rotation.refresh_from_db()
    assert not rotation.is_on
    assert place_due_weeks(rotation, DUE + WEEK) == []
    assert place_rotation_weeks(at("2026-12-21T20:00:00")) == []
    placed.meal_plan.refresh_from_db()
    assert placed.meal_plan.state == PlanState.UPCOMING  # what landed stays


def test_turning_on_the_first_time_starts_with_next_mondays_week(sp):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    rotation = turn_on(rotation, today=D(2026, 12, 16)).rotation  # a Wednesday
    assert (rotation.is_on, rotation.started_on) == (True, STARTED)
    # Next Monday's week is due now, so it lands right away.
    assert runs(rotation) == [(STARTED, RunResult.PLACED, False, sp.template.name)]


def test_turning_on_late_sunday_lands_mondays_week(sp, monkeypatch):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    # 23:30 Sunday Dec 20 in Los Angeles; already Monday in UTC.
    monkeypatch.setattr("rotation.services.weeks.timezone.now", lambda: at("2026-12-21T07:30:00"))
    rotation = turn_on(rotation).rotation
    assert rotation.started_on == STARTED
    assert runs(rotation) == [(STARTED, RunResult.PLACED, False, sp.template.name)]
    # The hourly task at 00:07 Monday leaves it alone instead of marking it missed.
    [run] = place_rotation_weeks(at("2026-12-21T08:07:00"))
    assert (run.week_start, run.result) == (STARTED + WEEK, RunResult.PLACED)  # next week's
    assert rotation.runs.get(week_start=STARTED).result == RunResult.PLACED


def test_turning_on_uses_the_households_own_date(sp, monkeypatch):
    sp.household.timezone = "Pacific/Auckland"
    sp.household.save(update_fields=["timezone"])
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    # The same instant is Monday Dec 21 in Auckland, so its first week is Dec 28.
    monkeypatch.setattr("rotation.services.weeks.timezone.now", lambda: at("2026-12-21T07:30:00"))
    rotation = turn_on(rotation).rotation
    assert rotation.started_on == STARTED + WEEK
    assert runs(rotation) == [(STARTED + WEEK, RunResult.PLACED, False, sp.template.name)]


def test_turning_on_again_keeps_the_start_and_skips_the_weeks_it_was_off(sp):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    turn_on(rotation, today=DUE)
    turn_off(rotation)

    rotation = turn_on(rotation, today=D(2027, 1, 13)).rotation  # Wednesday, 3 weeks later

    assert rotation.started_on == STARTED
    name = sp.template.name
    assert runs(rotation) == [
        (STARTED, RunResult.PLACED, False, name),
        (D(2026, 12, 28), RunResult.SKIPPED, False, name),  # off
        (D(2027, 1, 4), RunResult.SKIPPED, False, name),  # off
        (D(2027, 1, 11), RunResult.SKIPPED, False, name),  # this week: already started
        (D(2027, 1, 18), RunResult.PLACED, False, name),  # fills from today on
    ]


def test_turning_on_twice_does_nothing_more(sp):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    turn_on(rotation, today=DUE)
    turn_on(rotation, today=DUE)
    assert rotation.runs.count() == 1


def test_turning_on_reports_a_week_it_couldnt_place(sp):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)
    PlanTemplate.objects.filter(pk=sp.template.pk).update(is_draft=True)
    placed = turn_on(rotation, today=DUE)
    assert placed.failed and placed.error == ""
    assert [run.result for run in placed.runs] == [RunResult.FAILED]
    assert placed.rotation.is_on


def test_turning_on_reports_placing_that_stopped(sp, monkeypatch):
    rotation = rotate(sp, sp.template, started_on=None, is_on=False)

    def boom(rotation, today):
        raise RuntimeError("lost the lock")

    monkeypatch.setattr("rotation.services.edits.place_due_weeks", boom)
    placed = turn_on(rotation, today=DUE)
    assert placed.failed and placed.error == PLACE_LATER and placed.runs == []
    rotation.refresh_from_db()
    assert rotation.is_on and rotation.started_on == STARTED  # stays on; the task catches up
    monkeypatch.undo()
    [run] = place_rotation_weeks(at("2026-12-14T20:00:00"))
    assert (run.week_start, run.result) == (STARTED, RunResult.PLACED)


def test_the_switch_is_disabled_while_the_list_is_empty(sp):
    rotation = rotate(sp, started_on=None, is_on=False)
    with pytest.raises(EditError, match="Add a plan"):
        turn_on(rotation, today=DUE)
    rotation.refresh_from_db()
    assert (rotation.is_on, rotation.started_on) == (False, None)


def test_removing_the_last_row_turns_it_off(sp):
    rotation = rotate(sp, sp.template)
    remove_entry(rotation.entries.get())
    rotation.refresh_from_db()
    assert not rotation.is_on and rotation.started_on == STARTED


# Adding rows


def test_add_a_saved_plan_at_the_end_and_get_its_week(sp):
    a, b, c = saved(sp, "A"), saved(sp, "B"), saved(sp, "C")
    rotation = rotate(sp, a, b)
    place_due_weeks(rotation, DUE)  # Dec 21 lands with A

    row = add_to_rotation(sp.household, template=c, today=DUE)

    assert order(rotation) == [(0, "A"), (1, "B"), (2, "C")]
    assert row.entry.template == c and row.week_start == STARTED + 2 * WEEK  # Jan 4: row 3 of 3


def test_a_row_added_at_the_end_lands_after_the_rows_ahead_of_it(sp):
    a, b = saved(sp, "A"), saved(sp, "B")
    rotation = rotate(sp, a)
    place_due_weeks(rotation, STARTED)  # Dec 21 (this week) and Dec 28 both land with A
    assert [r[0] for r in runs(rotation)] == [STARTED, STARTED + WEEK]

    row = add_to_rotation(sp.household, template=b, today=STARTED)

    # The first open week (Jan 4) takes the row after A, the latest landed: B.
    assert row.week_start == STARTED + 2 * WEEK
    [placed] = place_due_weeks(rotation, STARTED + WEEK)
    assert (placed.week_start, placed.entry.template) == (row.week_start, b)
    [placed] = place_due_weeks(rotation, STARTED + 2 * WEEK)
    assert placed.entry.template == a


def test_add_to_a_household_without_a_rotation(sp):
    assert not Rotation.objects.filter(household=sp.household).exists()
    row = add_to_rotation(sp.household, template=sp.template, today=EARLY)
    rotation = Rotation.objects.get(household=sp.household)
    assert (rotation.is_on, rotation.started_on) == (False, None)  # adding doesn't turn it on
    assert row.week_start == D(2026, 12, 14)  # the week it would get if turned on today


def test_a_recipe_added_becomes_a_hidden_one_day_plan(sp):
    recipe = sp.versions["black-bean-quesadillas"].recipe
    row = add_to_rotation(sp.household, recipe=recipe, slot="lunch", today=EARLY)

    template = row.entry.template
    assert (template.is_hidden, template.days, template.cook_days) == (True, 1, [0])
    [meal] = template.meals.all()
    assert (meal.day, meal.slot, meal.recipe_version) == (
        0,
        "lunch",
        sp.versions["black-bean-quesadillas"],
    )
    assert set(meal.eaters.all()) == set(sp.household.members.all())
    assert template.pk not in {p.template.pk for p in saved_plans(sp.household, today=EARLY)}

    rotation = turn_on(row.entry.rotation, today=DUE).rotation
    [run] = rotation.runs.all()
    assert (run.result, run.meal_plan.days, run.meal_plan.start_date) == (
        RunResult.PLACED,
        1,
        STARTED,
    )


def test_a_recipe_row_defaults_to_dinner(sp):
    recipe = sp.versions["black-bean-quesadillas"].recipe
    row = add_to_rotation(sp.household, recipe=recipe, today=EARLY)
    assert row.entry.template.meals.get().slot == "dinner"


def test_a_callie_request_becomes_a_callie_row(sp):
    request = {"prompt": "  Quick dinners  ", "days": 5, "meals": ["dinner", "lunch"]}
    row = add_to_rotation(sp.household, callie_request=request, today=EARLY)
    entry = row.entry
    assert entry.is_callie
    assert (entry.prompt, entry.days, entry.meals) == ("Quick dinners", 5, ["lunch", "dinner"])


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        ({"prompt": " ", "days": 7, "meals": ["dinner"]}, "Tell Callie"),
        ({"prompt": "x", "days": 0, "meals": ["dinner"]}, "Pick 1 to 7 days"),
        ({"prompt": "x", "days": 8, "meals": ["dinner"]}, "Pick 1 to 7 days"),
        ({"prompt": "x", "days": True, "meals": ["dinner"]}, "Pick 1 to 7 days"),
        ({"prompt": "x", "days": 7, "meals": []}, "Pick at least one meal"),
        ({"prompt": "x", "days": 7, "meals": ["brunch"]}, "Pick at least one meal"),
        ({"prompt": "x", "days": 7, "meals": "dinner"}, "Pick at least one meal"),
    ],
)
def test_a_bad_callie_request_adds_nothing(sp, request_, message):
    with pytest.raises(EditError, match=message):
        add_to_rotation(sp.household, callie_request=request_, today=EARLY)
    assert not RotationEntry.objects.exists()


def test_drafts_and_archived_plans_cant_be_added(sp):
    draft = saved(sp, "Draft")
    PlanTemplate.objects.filter(pk=draft.pk).update(is_draft=True)
    with pytest.raises(EditError, match="Save the plan"):
        add_to_rotation(sp.household, template=draft, today=EARLY)
    archived = saved(sp, "Old")
    PlanTemplate.objects.filter(pk=archived.pk).update(is_archived=True)
    with pytest.raises(EditError, match="Archived plans"):
        add_to_rotation(sp.household, template=archived, today=EARLY)
    assert not RotationEntry.objects.exists()


def test_another_households_plan_cant_be_added(sp):
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    other = Household.objects.create(owner=user, timezone=LA)
    with pytest.raises(PlanTemplate.DoesNotExist):
        add_to_rotation(other, template=sp.template, today=EARLY)
    assert not RotationEntry.objects.exists()


def test_add_takes_exactly_one_source(sp):
    with pytest.raises(TypeError):
        add_to_rotation(sp.household, today=EARLY)
    with pytest.raises(TypeError):
        add_to_rotation(
            sp.household,
            template=sp.template,
            recipe=sp.versions["black-bean-quesadillas"].recipe,
            today=EARLY,
        )


# Archive


def test_archiving_a_plan_in_the_rotation_asks_first_and_removes_its_rows(sp):
    a, b = saved(sp, "A"), saved(sp, "B")
    rotation = rotate(sp, a, b, a)
    actor = Actor(sp.household.owner, "manual")

    with pytest.raises(InRotation) as asked:
        archive_template(a, actor)
    assert asked.value.rows == 2 and order(rotation) == [(0, "A"), (1, "B"), (2, "A")]

    archive_template(a, actor, remove_from_rotation=True)
    assert order(rotation) == [(0, "B")]
    rotation.refresh_from_db()
    assert rotation.is_on
    archive_template(b, actor, remove_from_rotation=True)
    rotation.refresh_from_db()
    assert not rotation.is_on


# Remove and reorder


def test_removing_a_row_moves_later_weeks_up(sp):
    a, b, c = saved(sp, "A"), saved(sp, "B"), saved(sp, "C")
    rotation = rotate(sp, a, b, c)
    week_2 = STARTED + 2 * WEEK
    assert entry_for_week(rotation, week_2).template == c

    remove_entry(rotation.entries.get(template=b))

    assert order(rotation) == [(0, "A"), (1, "C")]
    assert entry_for_week(rotation, STARTED + WEEK).template == c
    assert entry_for_week(rotation, week_2).template == a


def test_move_a_row(sp):
    a, b, c = saved(sp, "A"), saved(sp, "B"), saved(sp, "C")
    rotation = rotate(sp, a, b, c)
    rows = move_entry(rotation.entries.get(template=c), 0)
    assert [r.template.name for r in rows] == ["C", "A", "B"]
    assert order(rotation) == [(0, "C"), (1, "A"), (2, "B")]
    move_entry(rotation.entries.get(template=c), 2)
    assert order(rotation) == [(0, "A"), (1, "B"), (2, "C")]


@pytest.mark.parametrize("position", [-1, 3, "1", True, None])
def test_move_to_a_spot_outside_the_list(sp, position):
    rotation = rotate(sp, saved(sp, "A"), saved(sp, "B"), saved(sp, "C"))
    with pytest.raises(EditError, match="Pick a spot"):
        move_entry(rotation.entries.first(), position)
    assert order(rotation) == [(0, "A"), (1, "B"), (2, "C")]


def test_a_row_from_another_rotation_cant_be_moved_or_removed(sp):
    rotation = rotate(sp, saved(sp, "A"))
    entry = rotation.entries.get()
    entry.pk = 999_999
    with pytest.raises(RotationEntry.DoesNotExist):
        move_entry(entry, 0)
    with pytest.raises(RotationEntry.DoesNotExist):
        remove_entry(entry)


def test_edits_change_only_weeks_not_landed(sp):
    a, b, c = saved(sp, "A"), saved(sp, "B"), saved(sp, "C")
    rotation = rotate(sp, a, b)
    [landed] = place_due_weeks(rotation, DUE)  # Dec 21 with A
    plan = landed.meal_plan
    task = PrepTask.objects.filter(batch__plan=plan).first()
    task.checked = True
    task.save(update_fields=["checked"])
    meals = sorted(plan.meals.values_list("pk", "date", "slot", "recipe_version_id"))

    move_entry(rotation.entries.get(template=b), 0)  # B, A
    add_to_rotation(sp.household, template=c, today=DUE)  # B, A, C
    remove_entry(rotation.entries.get(template=a))  # B, C

    landed.refresh_from_db()
    plan.refresh_from_db()
    task.refresh_from_db()
    assert (landed.meal_plan, landed.entry) == (plan, None)  # kept, lost the removed row
    assert plan.state == PlanState.UPCOMING and task.checked
    assert sorted(plan.meals.values_list("pk", "date", "slot", "recipe_version_id")) == meals
    # Week 1 (Dec 28) uses the new order: row 1 mod 2 = C.
    [placed] = place_due_weeks(rotation, DUE + WEEK)
    assert (placed.week_start, placed.entry.template) == (STARTED + WEEK, c)


def test_a_moved_row_keeps_its_landed_week(sp):
    a, b = saved(sp, "A"), saved(sp, "B")
    rotation = rotate(sp, a, b)
    [landed] = place_due_weeks(rotation, DUE)  # Dec 21 with A
    move_entry(rotation.entries.get(template=a), 1)  # B, A
    rows = {row.entry.template.name: row for row in row_weeks(rotation, DUE)}
    assert (rows["A"].week_start, rows["A"].run) == (STARTED, landed)
    # B's week 0 landed for A, so B's next week is week 2.
    assert (rows["B"].week_start, rows["B"].run) == (STARTED + 2 * WEEK, None)


# Later weeks move up at any point in the cycle


def one_day(sp, name):
    """A 1-day saved plan with one dinner: quick to place many times."""
    template = PlanTemplate.objects.create(household=sp.household, name=name, days=1, cook_days=[0])
    meal = TemplateMeal.objects.create(
        template=template,
        recipe_version=sp.versions["black-bean-quesadillas"],
        day=0,
        slot="dinner",
        slot_index=0,
    )
    meal.eaters.set(sp.household.members.all())
    return template


def mondays(first, count):
    return [first + WEEK * k for k in range(count)]


def week_rows(rotation, after=None):
    """(week, row name) for each placed week, after `after` if given."""
    rows = rotation.runs.order_by("week_start").select_related("entry__template")
    if after is not None:
        rows = rows.filter(week_start__gt=after)
    return [(run.week_start, run.entry.template.name if run.entry else None) for run in rows]


def test_removing_a_row_mid_cycle_moves_later_weeks_up(sp):
    # The review's case: A, B, C, D from Dec 21, placed through Jan 25 (Jan 18 A, Jan 25 B).
    rows = {name: one_day(sp, name) for name in "ABCD"}
    rotation = rotate(sp, *rows.values())
    for day in mondays(DUE, 6):  # Dec 14 to Jan 18
        place_due_weeks(rotation, day)
    landed = week_rows(rotation)
    assert landed[-2:] == [(D(2027, 1, 18), "A"), (D(2027, 1, 25), "B")]

    remove_entry(rotation.entries.get(template=rows["A"]), today=D(2027, 1, 18))

    for day in mondays(D(2027, 1, 25), 4):
        place_due_weeks(rotation, day)
    assert week_rows(rotation, after=D(2027, 1, 25)) == [
        (D(2027, 2, 1), "C"),
        (D(2027, 2, 8), "D"),
        (D(2027, 2, 15), "B"),
        (D(2027, 2, 22), "C"),
    ]
    assert week_rows(rotation)[: len(landed)] == [
        (week, None if name == "A" else name) for week, name in landed
    ]  # landed weeks keep their plans; A's lose the row link


def expected(before, after, last):
    """The rule: the first open week takes the row after the latest landed one, in the new
    order (if that row is gone, the next one still there in the old order)."""
    if last is None:
        start = 0
    elif last in after:
        start = after.index(last) + 1
    else:
        i = before.index(last)
        start = after.index(next(r for r in before[i + 1 :] + before[:i] if r in after))
    return [after[(start + k) % len(after)] for k in range(2 * len(after))]


EDITS = [
    ("remove", "A"),
    ("remove", "C"),
    ("remove", "D"),
    ("add", "E"),
    ("move", "D", 0),
    ("move", "A", 3),
    ("move", "B", 2),
]


def add_open_run(rotation, extra, today):
    """Put a skip or failed week that hasn't started next to the landed ones."""
    latest = rotation.runs.order_by("-week_start").first()
    if extra == "skip-ahead":
        week = (latest.week_start if latest else STARTED - WEEK) + 2 * WEEK
        skip_week(rotation, week, today=today)
    elif extra == "skip-due":  # the latest landed week, taken back off the planner
        skip_week(rotation, latest.week_start if latest else STARTED, confirm=True, today=today)
    elif extra == "failed-next":
        week = latest.week_start + WEEK if latest else STARTED
        RotationRun.objects.create(
            rotation=rotation,
            week_start=week,
            entry=entry_for_week(rotation, week),
            result=RunResult.FAILED,
            reason="Broke.",
        )


def run_states(rotation, weeks):
    return {
        run.week_start: (run.skipped, run.result)
        for run in rotation.runs.filter(week_start__in=weeks)
    }


@pytest.mark.parametrize("extra", ["none", "skip-ahead", "skip-due", "failed-next"])
@pytest.mark.parametrize("landed_weeks", [0, 1, 2, 3, 5])
@pytest.mark.parametrize("edit", EDITS, ids=lambda e: "-".join(map(str, e)))
def test_edits_at_any_point_follow_on_from_the_latest_decided_week(sp, landed_weeks, edit, extra):
    rows = {name: one_day(sp, name) for name in "ABCDE"}
    rotation = rotate(sp, *(rows[name] for name in "ABCD"))
    days = mondays(DUE, landed_weeks)
    for day in days:
        place_due_weeks(rotation, day)
    today = days[-1] if days else EARLY
    add_open_run(rotation, extra, today)
    decided = [
        (run.week_start, run.entry.template.name)
        for run in rotation.runs.order_by("week_start").select_related("entry__template")
        if run.meal_plan_id or run.week_start <= today
    ]
    last_week, last = decided[-1] if decided else (None, None)
    first_open = last_week + WEEK if decided else STARTED
    open_runs = run_states(rotation, mondays(first_open, 20))
    before = list("ABCD")

    if edit[0] == "remove":
        remove_entry(rotation.entries.get(template=rows[edit[1]]), today=today)
        after = [r for r in before if r != edit[1]]
    elif edit[0] == "add":
        add_to_rotation(sp.household, template=rows[edit[1]], today=today)
        after = [*before, edit[1]]
    else:
        move_entry(rotation.entries.get(template=rows[edit[1]]), edit[2], today=today)
        after = [r for r in before if r != edit[1]]
        after.insert(edit[2], edit[1])
    assert [e.template.name for e in rotation.entries.order_by("position")] == after
    rotation.refresh_from_db()

    want = expected(before, after, last)
    weeks = mondays(first_open, len(want))
    # Each row's next open week on the Rotation page is where placement puts it, and a skip or
    # failed week shows on the row that now owns its date.
    page = {row.entry.template.name: row for row in row_weeks(rotation, today)}
    for name in after:
        free = next(w for w, n in zip(weeks, want, strict=True) if n == name and w not in open_runs)
        assert page[name].next_open == free, name
    for week in open_runs:
        owner = want[weeks.index(week)]
        assert rotation.runs.get(week_start=week).entry.template.name == owner
        # The owner shows it, unless it shows an earlier week of its own first.
        assert page[owner].week_start <= week and page[owner].run is not None

    for day in mondays(first_open - WEEK, len(want)):
        place_due_weeks(rotation, max(day, DUE))
    placed = week_rows(rotation, after=last_week)
    assert [name for _, name in placed] == want
    assert [week for week, _ in placed] == weeks
    assert run_states(rotation, list(open_runs)) == open_runs  # still skipped or failed
    removed = edit[1] if edit[0] == "remove" else None
    assert week_rows(rotation)[: len(decided)] == [
        (week, None if name == removed else name) for week, name in decided
    ]


def test_saved_plans_next_use_matches_placement_after_a_reorder(sp):
    # The review's case: skip A's Dec 21, then move A to spot 1 (B, A, C).
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    skip_week(rotation, STARTED, today=DUE)
    move_entry(rotation.entries.get(template=a), 1, today=DUE)

    uses = {p.template.name: p.next_use for p in saved_plans(sp.household, today=DUE)}

    for day in mondays(DUE, 6):
        place_due_weeks(rotation, day)
    first = {}
    for week, name in week_rows(rotation, after=STARTED):
        first.setdefault(name, week)
    for name in "ABC":
        assert (uses[name].where, uses[name].start) == ("rotation", first[name]), name
    # Nothing was decided yet, so the new order starts over: the Dec 21 skip keeps its date and
    # now sits on B's row (still reachable for Don't skip), and A lands next.
    assert rotation.runs.get(week_start=STARTED).entry.template == b
    assert week_rows(rotation, after=STARTED)[:3] == [
        (STARTED + WEEK, "A"),
        (STARTED + 2 * WEEK, "C"),
        (STARTED + 3 * WEEK, "B"),
    ]


def test_dont_skip_after_removing_the_row_before_it(sp):
    # The re-review's case: A, B, C from Dec 21; Dec 21 lands A. On Dec 22 skip Dec 28 (B),
    # remove A, then Don't skip Dec 28.
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    place_due_weeks(rotation, DUE)
    today = STARTED + DAY
    skip_week(rotation, STARTED + WEEK, today=today)
    remove_entry(rotation.entries.get(template=a), today=today)

    [run] = unskip_week(rotation, STARTED + WEEK, today=today)
    place_due_weeks(rotation, STARTED + WEEK)

    assert week_rows(rotation, after=STARTED) == [(STARTED + WEEK, "B"), (STARTED + 2 * WEEK, "C")]
    assert run.result == RunResult.PLACED


def test_try_again_after_removing_the_row_before_it(sp):
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    place_due_weeks(rotation, DUE)
    today = STARTED + DAY
    RotationRun.objects.create(
        rotation=rotation,
        week_start=STARTED + WEEK,
        entry=rotation.entries.get(template=b),
        result=RunResult.FAILED,
        reason="Broke.",
    )
    remove_entry(rotation.entries.get(template=a), today=today)

    [run] = retry_week(rotation, STARTED + WEEK, today=today)
    place_due_weeks(rotation, STARTED + WEEK)

    assert run.result == RunResult.PLACED
    assert week_rows(rotation, after=STARTED) == [(STARTED + WEEK, "B"), (STARTED + 2 * WEEK, "C")]


def test_a_future_skip_moves_with_its_date_after_a_reorder(sp):
    # The re-review's case: A, B, C, D; Dec 21 lands A; skip Jan 11 (D's week); move D to spot 1.
    rows = {name: one_day(sp, name) for name in "ABCD"}
    rotation = rotate(sp, *rows.values())
    place_due_weeks(rotation, DUE)
    skip_week(rotation, D(2027, 1, 11), today=DUE)
    move_entry(rotation.entries.get(template=rows["D"]), 1, today=DUE)  # A, D, B, C

    skip = rotation.runs.get(week_start=D(2027, 1, 11))
    assert skip.skipped and skip.entry.template.name == "C"  # C's turn now, skipped
    page = {row.entry.template.name: row for row in row_weeks(rotation, DUE)}
    assert (page["C"].week_start, page["C"].run) == (D(2027, 1, 11), skip)  # Don't skip is there

    for day in mondays(DUE + WEEK, 7):
        place_due_weeks(rotation, day)
    assert week_rows(rotation) == [
        (STARTED, "A"),
        (D(2026, 12, 28), "D"),
        (D(2027, 1, 4), "B"),
        (D(2027, 1, 11), "C"),  # skipped
        (D(2027, 1, 18), "A"),
        (D(2027, 1, 25), "D"),
        (D(2027, 2, 1), "B"),
        (D(2027, 2, 8), "C"),
    ]
    assert rotation.runs.get(week_start=D(2027, 1, 11)).skipped


def test_dont_skip_a_future_skip_after_a_reorder(sp):
    rows = {name: one_day(sp, name) for name in "ABCD"}
    rotation = rotate(sp, *rows.values())
    place_due_weeks(rotation, DUE)
    skip_week(rotation, D(2027, 1, 11), today=DUE)
    move_entry(rotation.entries.get(template=rows["D"]), 1, today=DUE)

    unskip_week(rotation, D(2027, 1, 11), today=DUE)
    for day in mondays(DUE + WEEK, 4):
        place_due_weeks(rotation, day)
    assert [name for _, name in week_rows(rotation)] == ["A", "D", "B", "C", "A"]


def test_emptying_and_rebuilding_a_started_rotation_starts_from_row_1(sp):
    # The re-review's case: one row A, placed through Jan 4. Remove A on Dec 28, add A, B, C.
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a)
    for day in mondays(DUE, 3):
        place_due_weeks(rotation, day)
    today = D(2026, 12, 28)
    remove_entry(rotation.entries.get(), today=today)
    for template in (a, b, c):
        add_to_rotation(sp.household, template=template, today=today)
    turn_on(rotation, today=today)

    for day in mondays(D(2027, 1, 4), 3):
        place_due_weeks(rotation, day)
    assert week_rows(rotation, after=D(2027, 1, 4)) == [
        (D(2027, 1, 11), "A"),
        (D(2027, 1, 18), "B"),
        (D(2027, 1, 25), "C"),
    ]


def test_dont_skip_a_landed_week_whose_row_was_removed(sp):
    # The review's case: A, B, C; Dec 28 landed B. On Dec 22 remove B (the anchor goes to C on
    # Jan 4), skip Dec 28 with confirm, then Don't skip: B's plan goes back on Dec 28, then C, A.
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    place_due_weeks(rotation, DUE)
    place_due_weeks(rotation, STARTED)
    assert week_rows(rotation) == [(STARTED, "A"), (STARTED + WEEK, "B")]
    today = STARTED + DAY
    remove_entry(rotation.entries.get(template=b), today=today)
    landed = skip_week(rotation, STARTED + WEEK, confirm=True, today=today).meal_plan

    [run] = unskip_week(rotation, STARTED + WEEK, today=today)
    for day in mondays(STARTED + WEEK, 3):
        place_due_weeks(rotation, day)

    assert (run.meal_plan, run.meal_plan.name) == (landed, "B")
    assert week_rows(rotation, after=STARTED) == [
        (STARTED + WEEK, None),  # B's plan; its row is gone
        (STARTED + 2 * WEEK, "C"),
        (STARTED + 3 * WEEK, "A"),
        (STARTED + 4 * WEEK, "C"),
    ]


def test_rebuilding_after_time_off_counts_the_weeks_it_was_off(sp):
    # docs/schedules.md: rows restart at the week after the latest landed one, and weeks while
    # off count as skipped. One row A, Dec 21 and Dec 28 landed; emptied Dec 22, rebuilt Jan 20.
    a, b = one_day(sp, "A"), one_day(sp, "B")
    rotation = rotate(sp, a)
    place_due_weeks(rotation, DUE)
    place_due_weeks(rotation, STARTED)
    remove_entry(rotation.entries.get(), today=STARTED + DAY)
    today = D(2027, 1, 20)
    for template in (a, b):
        add_to_rotation(sp.household, template=template, today=today)

    turn_on(rotation, today=today)

    assert runs(rotation)[2:] == [
        (D(2027, 1, 4), RunResult.SKIPPED, False, "A"),
        (D(2027, 1, 11), RunResult.SKIPPED, False, "B"),
        (D(2027, 1, 18), RunResult.SKIPPED, False, "A"),
        (D(2027, 1, 25), RunResult.PLACED, False, "B"),
    ]


# Races


def _together(*calls):
    """Run each call on its own thread and connection, released at once. Returns results or
    errors in call order."""
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def go(i, call):
        try:
            barrier.wait()
            results[i] = call()
        except Exception as error:
            results[i] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


@pytest.fixture
def tsp(transactional_db):
    sp = sample_plan()
    sp.household.timezone = LA
    sp.household.save(update_fields=["timezone"])
    return sp


def test_skip_and_placement_at_once_never_both_land(tsp):
    rotation = rotate(tsp, tsp.template)
    placed, skipped = _together(
        lambda: place_due_weeks(rotation, DUE),
        lambda: skip_week(rotation, STARTED, today=DUE),
    )
    [run] = rotation.runs.all()
    if isinstance(skipped, OnPlanner):  # placement went first; skip asked
        assert run.result == RunResult.PLACED and live_plans(STARTED).count() == 1
    else:  # skip went first; placement found the week taken
        assert placed == [] and run.skipped and not live_plans(STARTED).exists()


def test_two_adds_at_once_get_their_own_spots(tsp):
    a, b = saved(tsp, "A"), saved(tsp, "B")
    results = _together(
        lambda: add_to_rotation(tsp.household, template=a, today=EARLY),
        lambda: add_to_rotation(tsp.household, template=b, today=EARLY),
    )
    assert not any(isinstance(r, Exception) for r in results), results
    rotation = Rotation.objects.get(household=tsp.household)
    assert sorted(p for p, _ in order(rotation)) == [0, 1]


def test_two_turn_ons_at_once_place_the_week_once(tsp):
    rotation = rotate(tsp, tsp.template, started_on=None, is_on=False)
    results = _together(lambda: turn_on(rotation, today=DUE), lambda: turn_on(rotation, today=DUE))
    assert not any(isinstance(r, Exception) for r in results), results
    assert runs(rotation) == [(STARTED, RunResult.PLACED, False, tsp.template.name)]
    assert live_plans(STARTED).count() == 1


def test_archive_and_add_at_once_leave_no_archived_row(tsp):
    a = saved(tsp, "A")
    actor = Actor(tsp.household.owner, "manual")
    _together(
        lambda: archive_template(a, actor, remove_from_rotation=True),
        lambda: add_to_rotation(tsp.household, template=a, today=EARLY),
    )
    a.refresh_from_db()
    assert not (a.is_archived and RotationEntry.objects.filter(template=a).exists())


def test_dont_skip_a_landed_week_after_a_reorder_keeps_its_row(sp):
    # The round 2 re-review's case: A, B, C from Dec 21. On Dec 22, with Dec 28 already landed
    # as B, move C to spot 1, skip Dec 28, then Don't skip. Dec 28 lands B again, not C.
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    place_due_weeks(rotation, DUE)
    today = STARTED + DAY
    place_due_weeks(rotation, today)
    assert week_rows(rotation, after=STARTED) == [(STARTED + WEEK, "B")]
    move_entry(rotation.entries.get(template=c), 0, today=today)
    skip_week(rotation, STARTED + WEEK, today=today, confirm=True)

    [run] = unskip_week(rotation, STARTED + WEEK, today=today)
    place_due_weeks(rotation, STARTED + WEEK)

    assert run.result == RunResult.PLACED
    assert week_rows(rotation, after=STARTED)[:2] == [
        (STARTED + WEEK, "B"),
        (STARTED + 2 * WEEK, "C"),
    ]


def test_dont_skip_a_landed_week_keeps_its_row_through_off_and_on(sp):
    # The round 3 re-review's case: the kept row must survive any placement path, not just the
    # one Don't skip runs itself. Move C first, skip Dec 28 (B), turn off, Don't skip, turn on.
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    place_due_weeks(rotation, DUE)
    today = STARTED + DAY
    place_due_weeks(rotation, today)
    move_entry(rotation.entries.get(template=c), 1, today=today)
    skip_week(rotation, STARTED + WEEK, today=today, confirm=True)
    turn_off(rotation)
    [run] = unskip_week(rotation, STARTED + WEEK, today=today)  # its plan goes back while off
    assert run.result == RunResult.PLACED
    turn_on(rotation, today=today)
    place_due_weeks(rotation, STARTED + WEEK)
    place_due_weeks(rotation, STARTED + 2 * WEEK)

    assert week_rows(rotation, after=STARTED)[:3] == [
        (STARTED + WEEK, "B"),
        (STARTED + 2 * WEEK, "A"),
        (STARTED + 3 * WEEK, "C"),
    ]
