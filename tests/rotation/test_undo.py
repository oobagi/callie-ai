"""Undo for rotation edits (#199): Remove from rotation's Undo, Don't skip on a started week, and
Try again on a discarded Callie draft."""

import datetime
import json
from html import unescape
from unittest import mock

import pytest
from django.db import connection
from django.urls import reverse

from ai.drafts import discard_draft
from ai.models import GenerationRun, RunState
from ai.work import execute_run
from planning.models import ChangeSource, PlanState
from planning.services.edits import Actor, EditError
from planning.services.library import archive_template
from rotation.models import RunResult
from rotation.services.callie import can_retry, sync_callie_weeks
from rotation.services.edits import (
    Removed,
    add_to_rotation,
    remove_entry,
    restore_entry,
    retry_week,
    skip_week,
)
from rotation.services.placement import place_due_weeks, place_rotation_weeks

from . import test_placement
from .test_edits import one_day, week_rows
from .test_placement import MONDAY_LA, STARTED, WEEK, rotate

sp = test_placement.sp

pytestmark = pytest.mark.django_db

D = datetime.date
DAY = datetime.timedelta(days=1)
DUE = D(2026, 12, 14)


@pytest.fixture(autouse=True)
def empty_queue():
    yield
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


def names(rotation):
    return [row.template.name if row.template else row.prompt for row in rotation.entries.all()]


def through_session(removed):
    """What the view keeps in the session and reads back."""
    return Removed.from_dict(json.loads(json.dumps(removed.to_dict())))


# Remove from rotation, then Undo


def test_undo_puts_a_removed_row_back_with_the_same_weeks(sp):
    a, b, c = one_day(sp, "A"), one_day(sp, "B"), one_day(sp, "C")
    rotation = rotate(sp, a, b, c)
    place_due_weeks(rotation, DUE)
    place_due_weeks(rotation, STARTED)  # Dec 28 lands B
    today = STARTED + DAY
    removed = remove_entry(rotation.entries.get(template=b), today=today)
    assert names(rotation) == ["A", "C"]
    assert week_rows(rotation)[1] == (STARTED + WEEK, None)

    row = restore_entry(rotation, through_session(removed), today=today)

    rotation.refresh_from_db()
    assert (row.pk, row.position, row.template) == (removed.entry_id, 1, b)
    assert names(rotation) == ["A", "B", "C"]
    assert (rotation.anchor_week, rotation.anchor_position) == (None, 0)  # as before the remove
    for day in (STARTED + WEEK, STARTED + 2 * WEEK):
        place_due_weeks(rotation, day)
    assert week_rows(rotation) == [
        (STARTED, "A"),
        (STARTED + WEEK, "B"),  # the landed week has its row again
        (STARTED + 2 * WEEK, "C"),
        (STARTED + 3 * WEEK, "A"),
    ]


def test_undo_on_the_last_row_turns_the_rotation_back_on(sp):
    rotation = rotate(sp, sp.template)
    removed = remove_entry(rotation.entries.get(), today=DUE)
    rotation.refresh_from_db()
    assert not rotation.is_on

    restore_entry(rotation, removed, today=DUE)

    rotation.refresh_from_db()
    assert rotation.is_on and names(rotation) == [sp.template.name]
    assert rotation.runs.get(week_start=STARTED).result == RunResult.PLACED  # due, so it lands


def test_undo_keeps_a_rotation_that_was_off_off(sp):
    rotation = rotate(sp, sp.template, one_day(sp, "B"), is_on=False)
    removed = remove_entry(rotation.entries.get(template=sp.template), today=DUE)
    restore_entry(rotation, removed, today=DUE)
    rotation.refresh_from_db()
    assert not rotation.is_on and names(rotation) == [sp.template.name, "B"]


def test_undo_brings_back_a_callie_row(sp):
    rotation = rotate(sp, sp.template, "Easy dinners")
    removed = remove_entry(rotation.entries.get(template=None), today=DUE)
    row = restore_entry(rotation, through_session(removed), today=DUE)
    assert (row.prompt, row.days, row.meals, row.position) == ("Easy dinners", 7, ["dinner"], 1)


def test_undo_twice_returns_the_row(sp):
    rotation = rotate(sp, sp.template, one_day(sp, "B"))
    removed = remove_entry(rotation.entries.get(template=sp.template), today=DUE)
    row = restore_entry(rotation, removed, today=DUE)
    assert restore_entry(rotation, removed, today=DUE) == row
    assert rotation.entries.count() == 2


def test_undo_after_the_rotation_changed_is_refused(sp):
    rotation = rotate(sp, sp.template, one_day(sp, "B"))
    removed = remove_entry(rotation.entries.get(template=sp.template), today=DUE)
    add_to_rotation(sp.household, template=one_day(sp, "C"), today=DUE)
    with pytest.raises(EditError, match="changed since"):
        restore_entry(rotation, removed, today=DUE)
    assert names(rotation) == ["B", "C"]


def test_undo_of_an_archived_plan_is_refused(sp):
    b = one_day(sp, "B")
    rotation = rotate(sp, sp.template, b)
    removed = remove_entry(rotation.entries.get(template=b), today=DUE)
    archive_template(b, Actor(sp.household.owner, ChangeSource.MANUAL))
    with pytest.raises(EditError, match="Archived"):
        restore_entry(rotation, removed, today=DUE)


# Don't skip on a started week


def test_a_skipped_week_that_started_offers_dont_skip_only_with_a_plan_to_put_back(sp):
    from rotation.services.edits import can_unskip

    rotation = rotate(sp, sp.template, sp.template)
    [placed] = place_due_weeks(rotation, DUE)
    landed = skip_week(rotation, STARTED, confirm=True, today=DUE)
    never = skip_week(rotation, STARTED + WEEK, today=DUE)  # skipped before it landed

    started = STARTED + WEEK + DAY
    assert can_unskip(landed, STARTED + 6 * DAY) and not can_unskip(landed, started)
    assert can_unskip(never, DUE) and not can_unskip(never, started)
    assert landed.meal_plan == placed.meal_plan


def test_a_started_week_with_no_plan_on_the_planner_cant_be_skipped(sp):
    rotation = rotate(sp, sp.template)
    run = rotation.runs.create(week_start=STARTED, result=RunResult.FAILED, reason="Broke.")
    with pytest.raises(EditError, match="has started, so it can't be skipped"):
        skip_week(rotation, STARTED, today=STARTED + DAY)
    run.refresh_from_db()
    assert run.result == RunResult.FAILED


def removed_by_hand(sp, rotation):
    """Place the week, then remove its plan from its plan page (not a skip)."""
    from planning.services.placement import remove_plan

    [placed] = place_due_weeks(rotation, DUE)
    plan = placed.meal_plan
    remove_plan(plan, Actor(sp.household.owner, ChangeSource.MANUAL))
    return plan


def test_dont_skip_leaves_a_plan_removed_by_hand_removed_once_the_week_started(sp):
    # The review's repro: remove the plan by hand, skip before the week, Don't skip after it
    # started. The user's own removal stands.
    from rotation.services.edits import can_unskip, unskip_week

    rotation = rotate(sp, sp.template)
    plan = removed_by_hand(sp, rotation)
    run = skip_week(rotation, STARTED, today=DUE)  # off the planner already: no confirm

    started = STARTED + 2 * DAY
    assert not can_unskip(run, started)
    with pytest.raises(EditError, match="stays skipped"):
        unskip_week(rotation, STARTED, today=started)
    plan.refresh_from_db()
    run.refresh_from_db()
    assert (plan.state, run.result) == (PlanState.REMOVED, RunResult.SKIPPED)


def test_dont_skip_before_the_week_places_afresh_after_a_removal_by_hand(sp):
    from rotation.services.edits import unskip_week

    rotation = rotate(sp, sp.template)
    plan = removed_by_hand(sp, rotation)
    skip_week(rotation, STARTED, today=DUE)

    [run] = unskip_week(rotation, STARTED, today=DUE)

    plan.refresh_from_db()
    assert plan.state == PlanState.REMOVED  # stays removed
    assert run.result == RunResult.PLACED and run.meal_plan != plan


def test_dont_skip_on_a_started_week_keeps_prep_and_shopping_checks(sp):
    # #217: Don't skip rebuilt prep and shopping and cleared every check.
    from decimal import Decimal

    from planning.models import PrepTask
    from rotation.services.edits import unskip_week

    rotation = rotate(sp, sp.template)
    [placed] = place_due_weeks(rotation, DUE)
    plan = placed.meal_plan
    task = PrepTask.objects.filter(batch__plan=plan).order_by("id").first()
    task.checked = True
    task.save()
    line, other = plan.shopping_items.order_by("id")[:2]
    line.checked, line.user_amount = True, Decimal("750")
    line.save()
    keys = lambda row: (row.cook_date, row.ingredient_id, row.unit_dimension)  # noqa: E731
    skip_week(rotation, STARTED, confirm=True, today=STARTED + DAY)
    assert not plan.shopping_items.exists()

    [run] = unskip_week(rotation, STARTED, today=STARTED + 2 * DAY)

    assert run.meal_plan == plan
    rows = {keys(row): row for row in plan.shopping_items.all()}
    assert rows[keys(line)].checked and rows[keys(line)].user_amount == Decimal("750")
    assert not rows[keys(other)].checked
    checked = PrepTask.objects.filter(batch__plan=plan, checked=True)
    assert [(t.kind, t.step_id, t.meal_id) for t in checked] == [
        (task.kind, task.step_id, task.meal_id)
    ]


def test_planner_undo_cant_put_back_a_skipped_plan(sp):
    from planning.services.placement import restore_plan

    rotation = rotate(sp, sp.template)
    [placed] = place_due_weeks(rotation, DUE)
    skip_week(rotation, STARTED, confirm=True, today=DUE)
    plan = placed.meal_plan
    plan.refresh_from_db()
    with pytest.raises(EditError, match="can't be put back"):
        restore_plan(plan, plan.revision, Actor(sp.household.owner, ChangeSource.MANUAL))


# Try again on a discarded Callie draft


def drafted(sp):
    rotate(sp, "Easy dinners")
    [run] = place_rotation_weeks(MONDAY_LA)
    execute_run(run.generation_run_id)
    run.refresh_from_db()
    return run


def discarded(sp):
    run = drafted(sp)
    discard_draft(run.generation_run, Actor(sp.household.owner, ChangeSource.MANUAL))
    sync_callie_weeks(run.rotation, DUE)
    run.refresh_from_db()
    assert run.result == RunResult.NOT_APPROVED
    return run


def test_a_discarded_draft_can_be_tried_again_before_its_week(sp):
    run = discarded(sp)
    assert can_retry(run, DUE)

    [again] = retry_week(run.rotation, STARTED, today=DUE)

    assert (again.week_start, again.result) == (STARTED, RunResult.DRAFT_WAITING)
    assert again.generation_run.state == RunState.QUEUED  # Callie drafts afresh
    assert GenerationRun.objects.count() == 2


def test_a_discarded_draft_cant_be_tried_again_once_its_week_started(sp):
    run = discarded(sp)
    assert not can_retry(run, STARTED)
    with pytest.raises(EditError, match="has started"):
        retry_week(run.rotation, STARTED, today=STARTED)


def test_an_unapproved_week_that_ended_cant_be_tried_again(sp):
    run = drafted(sp)
    sync_callie_weeks(run.rotation, STARTED + WEEK)
    run.refresh_from_db()
    assert run.result == RunResult.NOT_APPROVED
    assert not can_retry(run, DUE)  # not discarded
    with pytest.raises(EditError, match="Only a week that failed"):
        retry_week(run.rotation, STARTED, today=DUE)


# The Rotation page


@pytest.fixture
def owner(sp, client):
    client.force_login(sp.household.owner)
    with mock.patch("django.utils.timezone.now", return_value=MONDAY_LA):
        yield client


def page(response):
    assert response.status_code == 200
    return unescape(response.content.decode())


def test_remove_shows_undo_and_undo_puts_the_row_back(sp, owner):
    rotation = rotate(sp, sp.template, one_day(sp, "B"))
    row = rotation.entries.get(template=sp.template)

    text = page(owner.post(reverse("rotation:remove", args=[row.pk]), follow=True))

    restore = reverse("rotation:restore", args=[row.pk])
    assert "Removed from your rotation" in text and f'action="{restore}"' in text
    assert names(rotation) == ["B"]

    text = page(owner.post(restore, {"undo": "1"}, follow=True))

    assert "Back in your rotation" in text
    assert names(rotation) == [sp.template.name, "B"]
    text = page(owner.post(restore, {"undo": "1"}, follow=True))
    assert "Already back in your rotation" in text


def test_undo_from_another_session_cant_put_a_row_back(sp, owner):
    from django.test import Client

    rotation = rotate(sp, sp.template, one_day(sp, "B"))
    row = rotation.entries.get(template=sp.template)
    owner.post(reverse("rotation:remove", args=[row.pk]))
    other = Client()
    other.force_login(sp.household.owner)

    text = page(other.post(reverse("rotation:restore", args=[row.pk]), follow=True))

    assert "This can't be undone anymore." in text
    assert names(rotation) == ["B"]


def test_a_discarded_week_shows_try_again(sp, owner):
    run = discarded(sp)
    text = page(owner.get(reverse("rotation:rotation")))
    assert "Dec 21–27 · Not approved" in text and "Try again" in text

    owner.post(reverse("rotation:retry", args=[STARTED.isoformat()]))

    run.rotation.refresh_from_db()
    assert run.rotation.runs.get(week_start=STARTED).result == RunResult.DRAFT_WAITING


def test_the_menu_doesnt_offer_skip_on_a_started_week_whose_plan_was_removed(sp, owner):
    rotation = rotate(sp, sp.template)
    removed_by_hand(sp, rotation)
    with mock.patch("django.utils.timezone.now", return_value=MONDAY_LA + 9 * DAY):
        text = page(owner.get(reverse("rotation:rotation")))
    assert "Skip Dec 21–27" not in text and "comes off your planner" not in text


def test_dont_skip_shows_on_a_started_week_whose_plan_came_off(sp, owner):
    rotation = rotate(sp, sp.template)
    [placed] = place_rotation_weeks(MONDAY_LA)
    later = MONDAY_LA + 9 * DAY  # Wednesday Dec 23: the week started
    with mock.patch("django.utils.timezone.now", return_value=later):
        owner.post(reverse("rotation:skip", args=[STARTED.isoformat()]), {"confirm": "1"})
        assert "Don't skip" in page(owner.get(reverse("rotation:rotation")))
        owner.post(reverse("rotation:unskip", args=[STARTED.isoformat()]))

    placed.refresh_from_db()
    assert placed.result == RunResult.PLACED
    assert placed.meal_plan.state == PlanState.UPCOMING
    assert rotation.runs.count() == 1
