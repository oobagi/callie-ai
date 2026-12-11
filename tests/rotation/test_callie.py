"""Callie rows in the rotation (#43): drafts a week ahead, limits, approval, and results.

Drafts come from real runs on `AI_MODEL=test` (the scripted models in `ai.scripted`).
"""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from ai.drafts import discard_draft
from ai.limits import ONE_JOB, LimitReached
from ai.models import GenerationRun, RunKind, RunState
from ai.runs import start_run
from ai.scripted import FAIL_PROMPT
from ai.work import execute_run
from planning.models import ChangeSource, MealPlan, PlanTemplate
from planning.services.edits import Actor, EditError
from rotation.models import RotationEntry, RunResult
from rotation.services.callie import (
    DAYS_PASSED,
    WEEKLY_LIMIT,
    approve_rotation_draft,
    sync_callie_weeks,
)
from rotation.services.edits import add_to_rotation, retry_week, skip_week, turn_off, unskip_week
from rotation.services.placement import place_rotation_weeks

from . import test_placement
from .test_placement import MONDAY_LA, STARTED, WEEK, calendar, rotate, runs

# The placement tests' fixture: the sample plan's household in Los Angeles.
sp = test_placement.sp

pytestmark = pytest.mark.django_db

D = datetime.date
DUE = D(2026, 12, 14)  # the household's date at MONDAY_LA: the week of Dec 21 is due


@pytest.fixture(autouse=True)
def empty_queue():
    """procrastinate's tables aren't managed by Django, so clear the jobs a test deferred."""
    yield
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


def owner(sp):
    return Actor(sp.household.owner, ChangeSource.MANUAL)


def drafted(sp, prompt="Easy dinners"):
    """A rotation whose first week (a Callie row) has a ready draft. Returns its run."""
    rotate(sp, prompt)
    [run] = place_rotation_weeks(MONDAY_LA)
    execute_run(run.generation_run_id)
    run.refresh_from_db()
    return run


def shape(plan):
    """Each meal as (day offset from the week's Monday, slot, slot index, recipe version)."""
    return sorted(
        ((meal.date - STARTED).days, meal.slot, meal.slot_index, meal.recipe_version_id)
        for meal in plan.meals.all()
    )


def template_shape(template):
    return sorted(
        (meal.day, meal.slot, meal.slot_index, meal.recipe_version_id)
        for meal in template.meals.all()
    )


# Drafting a week ahead


def test_callie_week_drafts_a_week_ahead_from_the_rows_request(sp):
    rotation = rotate(sp, "Easy dinners")
    before = calendar()

    [run] = place_rotation_weeks(MONDAY_LA)

    assert runs(rotation) == [(STARTED, RunResult.DRAFT_WAITING, 0)]
    ai_run = run.generation_run
    assert ai_run.kind == RunKind.ROTATION
    assert ai_run.waits_for_slot
    assert ai_run.actor is None
    assert ai_run.request["prompt"] == "Easy dinners"
    assert (ai_run.request["days"], ai_run.request["meals"]) == (7, ["dinner"])
    assert calendar() == before

    # Repeats are no-ops: one run, one AI run.
    assert place_rotation_weeks(MONDAY_LA) == []
    assert GenerationRun.objects.count() == 1


def test_the_draft_is_an_ai_draft(sp):
    run = drafted(sp)
    ai_run = run.generation_run
    assert ai_run.state == RunState.READY, ai_run.error
    assert ai_run.draft.is_draft
    assert run.result == RunResult.DRAFT_WAITING


def test_a_missed_callie_week_is_skipped_without_an_ai_run(sp):
    rotation = rotate(sp, "Easy dinners")
    place_rotation_weeks(MONDAY_LA + WEEK)  # Dec 21 started; Dec 28 is due
    assert runs(rotation) == [
        (STARTED, RunResult.SKIPPED, 0),
        (STARTED + WEEK, RunResult.DRAFT_WAITING, 0),
    ]
    assert GenerationRun.objects.count() == 1


def test_rotation_runs_wait_for_the_slot_and_user_runs_are_still_refused(sp):
    request = {"days": 1, "meals": ["dinner"]}
    mine = start_run(sp.household, RunKind.NEW_PLAN, request, actor=sp.household.owner)
    rotation = rotate(sp, "Easy dinners")

    place_rotation_weeks(MONDAY_LA)  # queues behind my run
    assert runs(rotation) == [(STARTED, RunResult.DRAFT_WAITING, 0)]

    execute_run(mine.pk)
    with pytest.raises(LimitReached) as refused:  # the rotation run is still queued
        start_run(sp.household, RunKind.NEW_PLAN, request, actor=sp.household.owner)
    assert refused.value.limit == ONE_JOB


# Failures and Try again


def test_weekly_limit_fails_the_week_and_try_again_reruns_it(sp, settings):
    settings.AI_PLANS_PER_WEEK = 0
    rotation = rotate(sp, "Easy dinners")
    before = calendar()

    [run] = place_rotation_weeks(MONDAY_LA)

    assert (run.result, run.reason, run.generation_run) == (RunResult.FAILED, WEEKLY_LIMIT, None)
    assert not GenerationRun.objects.exists()
    assert calendar() == before

    # Still at the limit: Try again fails again.
    retry_week(rotation, STARTED, today=DUE)
    assert runs(rotation) == [(STARTED, RunResult.FAILED, 0)]

    settings.AI_PLANS_PER_WEEK = 1
    [again] = retry_week(rotation, STARTED, today=DUE)
    assert again.result == RunResult.DRAFT_WAITING
    assert again.generation_run.kind == RunKind.ROTATION


def test_a_failed_generation_fails_the_week_and_writes_no_plan_data(sp):
    templates = PlanTemplate.objects.count()
    run = drafted(sp, FAIL_PROMPT)
    assert run.generation_run.state == RunState.FAILED
    error = run.generation_run.error

    [synced] = sync_callie_weeks(run.rotation, DUE)

    run.refresh_from_db()
    assert synced == run
    assert (run.result, run.reason, run.generation_run) == (RunResult.FAILED, error, None)
    assert PlanTemplate.objects.count() == templates
    assert not MealPlan.objects.filter(start_date__gte=STARTED).exists()
    with pytest.raises(EditError, match=error):
        approve_rotation_draft(run, owner(sp), today=DUE)

    # Try again starts a fresh draft.
    [again] = retry_week(run.rotation, STARTED, today=DUE)
    assert again.result == RunResult.DRAFT_WAITING


def test_the_hourly_task_syncs_a_failed_generation(sp):
    run = drafted(sp, FAIL_PROMPT)
    place_rotation_weeks(MONDAY_LA)
    run.refresh_from_db()
    assert run.result == RunResult.FAILED


# Approval


def test_approving_saves_the_draft_and_places_it_on_its_week(sp):
    run = drafted(sp)
    ai_run = run.generation_run
    draft = ai_run.draft

    plan = approve_rotation_draft(run, owner(sp), today=DUE)

    run.refresh_from_db()
    ai_run.refresh_from_db()
    draft.refresh_from_db()
    assert (run.result, run.meal_plan) == (RunResult.PLACED, plan)
    assert ai_run.state == RunState.ACCEPTED
    assert not draft.is_draft  # joins Saved plans like any approved draft
    assert (plan.start_date, plan.days, plan.source_template) == (STARTED, draft.days, draft)
    assert shape(plan) == template_shape(draft)
    assert plan.batches.exists()


def test_approving_twice_places_the_week_once(sp):
    run = drafted(sp)
    plan = approve_rotation_draft(run, owner(sp), today=DUE)
    plans = MealPlan.objects.count()
    assert approve_rotation_draft(run, owner(sp), today=DUE) == plan
    assert MealPlan.objects.count() == plans


def test_approving_after_the_week_started_places_only_the_days_from_today(sp):
    run = drafted(sp)
    draft = run.generation_run.draft
    wednesday = STARTED + datetime.timedelta(days=2)

    plan = approve_rotation_draft(run, owner(sp), today=wednesday)

    assert (plan.start_date, plan.days) == (wednesday, 5)
    assert shape(plan) == [meal for meal in template_shape(draft) if meal[0] >= 2]
    assert min(plan.cook_dates) == wednesday
    assert not plan.meals.filter(date__lt=wednesday).exists()
    assert plan.batches.exists()


def test_an_unapproved_draft_lands_nothing_and_stays_waiting_after_the_week_starts(sp):
    run = drafted(sp)
    before = calendar()

    place_rotation_weeks(MONDAY_LA + WEEK)  # Dec 21 started
    run.refresh_from_db()
    assert run.result == RunResult.DRAFT_WAITING

    place_rotation_weeks(MONDAY_LA + 2 * WEEK)  # the week ended
    run.refresh_from_db()
    assert run.result == RunResult.NOT_APPROVED
    assert calendar() == before
    with pytest.raises(EditError, match="over"):
        approve_rotation_draft(run, owner(sp), today=DUE + 2 * WEEK)


def test_a_discarded_draft_is_not_approved(sp):
    run = drafted(sp)
    discard_draft(run.generation_run, owner(sp))
    sync_callie_weeks(run.rotation, DUE)
    run.refresh_from_db()
    assert run.result == RunResult.NOT_APPROVED
    with pytest.raises(EditError, match="discarded"):
        approve_rotation_draft(run, owner(sp), today=DUE)


def test_a_skipped_week_refuses_approval_and_discards_its_draft(sp):
    run = drafted(sp)
    skip_week(run.rotation, STARTED, today=DUE)

    with pytest.raises(EditError, match="skipped"):
        approve_rotation_draft(run, owner(sp), today=DUE)

    run.refresh_from_db()
    assert run.generation_run.state == RunState.DISCARDED
    assert (run.result, run.meal_plan) == (RunResult.SKIPPED, None)


def test_dont_skip_on_a_callie_week_keeps_its_draft(sp):
    run = drafted(sp)
    skip_week(run.rotation, STARTED, today=DUE)
    assert unskip_week(run.rotation, STARTED, today=DUE) == []

    run.refresh_from_db()
    assert (run.result, run.skipped) == (RunResult.DRAFT_WAITING, False)
    assert GenerationRun.objects.filter(household=sp.household).count() == 1
    plan = approve_rotation_draft(run, owner(sp), today=DUE)
    assert plan.start_date == STARTED


@pytest.mark.parametrize("state", [RunState.QUEUED, RunState.RUNNING])
def test_skipping_a_week_whose_draft_is_still_being_made_stops_it(sp, state):
    rotation = rotate(sp, "Easy dinners")
    [run] = place_rotation_weeks(MONDAY_LA)
    ai_run = run.generation_run
    GenerationRun.objects.filter(pk=ai_run.pk).update(state=state)  # RUNNING: a worker took it
    templates = PlanTemplate.objects.count()

    skip_week(rotation, STARTED, today=DUE)
    execute_run(ai_run.pk)  # the worker gets to it after the skip

    ai_run.refresh_from_db()
    assert (ai_run.state, ai_run.draft) == (RunState.CANCELLED, None)
    assert (ai_run.requests, ai_run.input_tokens) == (0, 0)  # no model call
    assert PlanTemplate.objects.count() == templates
    run.refresh_from_db()
    assert run.result == RunResult.SKIPPED


def test_dont_skip_after_a_skip_stopped_the_draft_drafts_afresh(sp):
    rotation = rotate(sp, "Easy dinners")
    [run] = place_rotation_weeks(MONDAY_LA)
    skip_week(rotation, STARTED, today=DUE)

    [again] = unskip_week(rotation, STARTED, today=DUE)

    assert again.result == RunResult.DRAFT_WAITING
    assert again.generation_run.state == RunState.QUEUED
    assert GenerationRun.objects.count() == 2


def test_dont_skip_on_an_approved_week_places_its_plan_again(sp):
    run = drafted(sp)
    plan = approve_rotation_draft(run, owner(sp), today=DUE)
    skip_week(run.rotation, STARTED, confirm=True, today=DUE)
    plan.refresh_from_db()
    assert plan.state == "removed"

    [again] = unskip_week(run.rotation, STARTED, today=DUE)

    assert again.pk == run.pk
    assert (again.result, again.skipped) == (RunResult.PLACED, False)
    assert again.meal_plan == plan  # the same dated plan, not a fresh copy
    assert again.meal_plan.start_date == STARTED and again.meal_plan.state != "removed"
    assert again.meal_plan.source_template == run.generation_run.draft
    assert GenerationRun.objects.count() == 1
    assert MealPlan.objects.filter(start_date=STARTED).exclude(state="removed").count() == 1


def short_drafted(sp, days):
    rotation = rotate(sp)
    RotationEntry.objects.create(
        rotation=rotation, position=0, prompt="Two easy dinners", days=days, meals=["dinner"]
    )
    [run] = place_rotation_weeks(MONDAY_LA)
    execute_run(run.generation_run_id)
    run.refresh_from_db()
    return run


def test_a_short_draft_is_not_approved_once_its_days_pass(sp):
    run = short_drafted(sp, 2)
    assert run.generation_run.draft.days == 2
    tuesday = STARTED + datetime.timedelta(days=1)
    wednesday = STARTED + datetime.timedelta(days=2)

    assert sync_callie_weeks(run.rotation, tuesday) == []  # its last day: still approvable
    [synced] = sync_callie_weeks(run.rotation, wednesday)

    assert (synced.result, synced.reason) == (RunResult.NOT_APPROVED, DAYS_PASSED)
    with pytest.raises(EditError, match="days have passed"):
        approve_rotation_draft(run, owner(sp), today=wednesday)


def test_a_week_turned_off_still_syncs(sp):
    run = drafted(sp, FAIL_PROMPT)
    turn_off(run.rotation)
    place_rotation_weeks(MONDAY_LA)
    run.refresh_from_db()
    assert run.result == RunResult.FAILED


def test_only_the_owner_can_approve(sp):
    run = drafted(sp)
    stranger = get_user_model().objects.create_user(username="stranger", email="s@example.com")
    with pytest.raises(type(run).DoesNotExist):
        approve_rotation_draft(run, Actor(stranger, ChangeSource.MANUAL), today=DUE)
    run.refresh_from_db()
    assert run.result == RunResult.DRAFT_WAITING


def test_a_callie_row_prompt_has_the_ai_requests_cap(sp):
    with pytest.raises(EditError, match="500"):
        add_to_rotation(
            sp.household, callie_request={"prompt": "x" * 501, "days": 7, "meals": ["dinner"]}
        )
