"""GenerationRun (#27, train slot M5), its links from PlanChange and RotationRun, and the
PlanRequest schema: constraints on a fresh database, household scoping, and deletion."""

import datetime

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from pydantic import ValidationError as SchemaError

from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from planning.models import ChangeSource, MealPlan, PlanChange, PlanTemplate
from rotation.models import Rotation, RotationRun

pytestmark = pytest.mark.django_db

MONDAY = datetime.date(2026, 12, 14)


def run(household, **fields):
    values = {"kind": RunKind.NEW_PLAN, "week_start": MONDAY, **fields}
    return GenerationRun.objects.create(household=household, **values)


def rejected(constraint, make):
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        make()
    assert f'"{constraint}"' in str(error.value)


# GenerationRun


def test_one_active_user_run_per_household(home, other):
    run(home)
    rejected("ai_run_one_active_per_household", lambda: run(home, state=RunState.RUNNING))
    # Waiting runs (rotation weeks) queue behind it; finished runs and other households are free.
    run(home, waits_for_slot=True)
    run(home, state=RunState.READY)
    run(home, state=RunState.FAILED)
    run(other)


def test_kind_and_state_are_checked(home):
    rejected("ai_run_kind_valid", lambda: run(home, kind="poem"))
    rejected("ai_run_state_valid", lambda: run(home, state="lost"))
    rejected("ai_run_cost_not_negative", lambda: run(home, state=RunState.DONE, cost=-1))


def test_draft_stays_in_the_household(home, other):
    theirs = PlanTemplate.objects.create(household=other, days=3, is_draft=True)
    with pytest.raises(ValidationError):
        run(home, draft=theirs)
    ours = PlanTemplate.objects.create(household=home, days=3, is_draft=True)
    made = run(home, draft=ours)
    assert ours.generation_run == made
    # Discarding the draft keeps the run and its record.
    ours.delete()
    made.refresh_from_db()
    assert made.draft is None


def test_runs_go_with_their_household(home):
    run(home)
    home.delete()
    assert not GenerationRun.objects.exists()


# PlanChange.run


def plan_change(target, made_by=None):
    return PlanChange.objects.create(
        plan=target, source=ChangeSource.CALLIE, summary="Changed dinner", before={}, run=made_by
    )


def test_plan_change_records_its_run(home):
    made = run(home, kind=RunKind.AGENT_TURN, state=RunState.DONE)
    change = plan_change(MealPlan.objects.create(household=home, start_date=MONDAY, days=7), made)
    assert list(made.plan_changes.all()) == [change]
    # History outlives the run.
    made.delete()
    change.refresh_from_db()
    assert change.run is None


def test_plan_change_run_stays_in_the_household(home, other):
    theirs = run(other, kind=RunKind.AGENT_TURN, state=RunState.DONE)
    with pytest.raises(ValidationError):
        plan_change(MealPlan.objects.create(household=home, start_date=MONDAY, days=7), theirs)
    template = PlanTemplate.objects.create(household=home, days=2)
    with pytest.raises(ValidationError):
        PlanChange.objects.create(
            template=template, source="callie", summary="x", before={}, run=theirs
        )


# RotationRun.generation_run


def test_rotation_run_links_one_generation_run(home):
    rotation = Rotation.objects.create(household=home, is_on=True, started_on=MONDAY)
    made = run(home, kind=RunKind.ROTATION, waits_for_slot=True)
    week = RotationRun.objects.create(rotation=rotation, week_start=MONDAY, generation_run=made)
    assert made.rotation_run == week
    rejected(
        "rotation_rotationrun_generation_run_id_key",
        lambda: RotationRun.objects.create(
            rotation=rotation, week_start=MONDAY + datetime.timedelta(days=7), generation_run=made
        ),
    )
    # The week keeps its record when the run goes.
    made.delete()
    week.refresh_from_db()
    assert week.generation_run is None


def test_rotation_run_generation_run_stays_in_the_household(home, other):
    rotation = Rotation.objects.create(household=home, is_on=True, started_on=MONDAY)
    with pytest.raises(ValidationError):
        RotationRun.objects.create(
            rotation=rotation, week_start=MONDAY, generation_run=run(other, kind=RunKind.ROTATION)
        )


# PlanRequest


def test_plan_request_accepts_a_plain_request():
    request = PlanRequest(days=5, meals=["dinner", "snack"], cook_days=[3, 0], prompt="  tofu ")
    assert request.cook_days == [0, 3]
    assert request.prompt == "tofu"
    assert request.model_dump(mode="json") == {
        "days": 5,
        "meals": ["dinner", "snack"],
        "eaters": [],
        "cook_days": [0, 3],
        "effort": None,
        "prompt": "tofu",
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"days": 0, "meals": ["dinner"]},
        {"days": 8, "meals": ["dinner"]},
        {"days": 3, "meals": []},
        {"days": 3, "meals": ["dinner", "dinner"]},
        {"days": 3, "meals": ["brunch"]},
        {"days": 3, "meals": ["dinner"], "cook_days": [3]},
        {"days": 3, "meals": ["dinner"], "eaters": [1, 1]},
        {"days": 3, "meals": ["dinner"], "prompt": "x" * 501},
        {"days": 3, "meals": ["dinner"], "household": 2},
    ],
)
def test_plan_request_refuses_bad_requests(fields):
    with pytest.raises(SchemaError):
        PlanRequest(**fields)
