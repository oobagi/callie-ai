"""Rotation models (#41, train slot M6): each constraint on a fresh database, household scoping,
and deletion behavior (docs/data.md#entities, docs/schedules.md)."""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from accounts.models import Household
from planning.models import MealPlan, PlanTemplate
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult

pytestmark = pytest.mark.django_db

MONDAY = datetime.date(2026, 12, 14)
TUESDAY = datetime.date(2026, 12, 15)


def rejected(constraint, make):
    """`make` fails on the named database constraint, not on something else."""
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        make()
        # Deferred constraints are checked at commit; a test never commits, so check now.
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert f'"{constraint}"' in str(error.value)


def household(name="home"):
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    return Household.objects.create(owner=user, name=name, timezone="America/Los_Angeles")


@pytest.fixture
def home():
    return household()


@pytest.fixture
def rotation(home):
    return Rotation.objects.create(household=home, is_on=True, started_on=MONDAY)


@pytest.fixture
def plan(home):
    return PlanTemplate.objects.create(household=home, name="Batch Sunday", days=7)


def callie_row(rotation, position, **overrides):
    fields = {"prompt": "Quick vegetarian dinners", "days": 5, "meals": ["dinner"]}
    return RotationEntry(rotation=rotation, position=position, **{**fields, **overrides})


def dated_plan(home, start=MONDAY):
    return MealPlan.objects.create(household=home, start_date=start, days=7)


# Rotation


def test_one_rotation_per_household(rotation, home):
    rejected("rotation_rotation_household_id_key", lambda: Rotation.objects.create(household=home))
    assert Household.objects.get(pk=home.pk).rotation == rotation


def test_rotation_has_only_switch_start_and_anchor(rotation):
    fields = {f.name for f in Rotation._meta.concrete_fields}
    assert fields == {
        "id",
        "household",
        "is_on",
        "started_on",
        "anchor_week",
        "anchor_position",
        "created_at",
        "updated_at",
    }


def test_started_on_is_a_monday(home):
    rejected(
        "rotation_rotation_start_monday",
        lambda: Rotation.objects.create(household=home, started_on=TUESDAY),
    )
    assert Rotation.objects.create(household=home, started_on=None).started_on is None


def test_a_rotation_that_is_on_has_a_start(home):
    rejected(
        "rotation_rotation_on_has_start",
        lambda: Rotation.objects.create(household=home, is_on=True),
    )
    off = Rotation.objects.create(household=home, is_on=False, started_on=MONDAY)
    assert off.started_on == MONDAY


# Entries


def test_a_row_is_a_saved_plan(rotation, plan):
    row = RotationEntry.objects.create(rotation=rotation, position=0, template=plan)
    assert not row.is_callie
    assert list(plan.rotation_entries.all()) == [row]


def test_a_recipe_row_is_a_hidden_one_day_plan(rotation, home):
    hidden = PlanTemplate.objects.create(household=home, name="Chili", days=1, is_hidden=True)
    row = RotationEntry.objects.create(rotation=rotation, position=0, template=hidden)
    row.full_clean()


def test_a_row_is_a_callie_request(rotation):
    row = callie_row(rotation, 0)
    row.save()
    row.refresh_from_db()
    assert row.is_callie
    assert (row.prompt, row.days, row.meals) == ("Quick vegetarian dinners", 5, ["dinner"])


@pytest.mark.parametrize(
    "fields",
    [
        {"prompt": "", "days": None, "meals": None},  # neither
        {"prompt": "Dinners", "days": 5, "meals": ["dinner"], "with_template": True},  # both
        {"prompt": "Dinners", "days": None, "meals": None, "with_template": True},
        {"prompt": "", "days": 5, "meals": ["dinner"]},  # no prompt
        {"prompt": " \n\t ", "days": 5, "meals": ["dinner"]},  # blank prompt
        {"prompt": "Dinners", "days": None, "meals": ["dinner"]},  # no days
        {"prompt": "Dinners", "days": 0, "meals": ["dinner"]},
        {"prompt": "Dinners", "days": 8, "meals": ["dinner"]},
        {"prompt": "Dinners", "days": 5, "meals": None},  # no meals
        {"prompt": "Dinners", "days": 5, "meals": []},
        {"prompt": "Dinners", "days": 5, "meals": ["brunch"]},
    ],
)
def test_a_row_is_exactly_one_kind(rotation, plan, fields):
    fields = dict(fields)
    template = plan if fields.pop("with_template", False) else None
    rejected(
        "rotation_entry_plan_or_callie",
        lambda: RotationEntry.objects.create(
            rotation=rotation, position=0, template=template, **fields
        ),
    )


def test_positions_are_unique_but_can_swap(rotation, plan):
    first = RotationEntry.objects.create(rotation=rotation, position=0, template=plan)
    second = callie_row(rotation, 1)
    second.save()
    rejected(
        "rotation_entry_position_unique",
        lambda: RotationEntry.objects.create(rotation=rotation, position=1, template=plan),
    )

    with transaction.atomic():
        RotationEntry.objects.filter(pk=first.pk).update(position=1)
        RotationEntry.objects.filter(pk=second.pk).update(position=0)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert list(rotation.entries.values_list("pk", flat=True)) == [second.pk, first.pk]


def test_rows_use_only_this_households_plans(rotation):
    elsewhere = PlanTemplate.objects.create(household=household("other"), days=7)
    with pytest.raises(ValidationError, match="another household"):
        RotationEntry.objects.create(rotation=rotation, position=0, template=elsewhere)
    assert not RotationEntry.objects.exists()


@pytest.mark.parametrize("flag", ["is_draft", "is_archived"])
def test_drafts_and_archived_plans_cannot_join(rotation, plan, flag):
    setattr(plan, flag, True)
    plan.save()
    with pytest.raises(ValidationError, match="can't join"):
        RotationEntry(rotation=rotation, position=0, template=plan).full_clean()


def test_deleting_a_saved_plan_removes_its_rows(rotation, plan):
    RotationEntry.objects.create(rotation=rotation, position=0, template=plan)
    callie_row(rotation, 1).save()
    plan.delete()
    assert list(rotation.entries.values_list("position", flat=True)) == [1]


# Runs


def test_one_run_per_week(rotation):
    RotationRun.objects.create(rotation=rotation, week_start=MONDAY, result=RunResult.PLACED)
    rejected(
        "rotation_run_week_unique",
        lambda: RotationRun.objects.create(rotation=rotation, week_start=MONDAY),
    )
    other = Rotation.objects.create(household=household("other"))
    RotationRun.objects.create(rotation=other, week_start=MONDAY)


def test_a_run_week_starts_on_monday(rotation):
    rejected(
        "rotation_run_week_monday",
        lambda: RotationRun.objects.create(rotation=rotation, week_start=TUESDAY),
    )
    with pytest.raises(ValidationError, match="Monday"):
        RotationRun(rotation=rotation, week_start=TUESDAY).full_clean()


def test_a_skipped_week_has_result_skipped(rotation):
    rejected(
        "rotation_run_skipped_result",
        lambda: RotationRun.objects.create(
            rotation=rotation, week_start=MONDAY, skipped=True, result=RunResult.PLACED
        ),
    )
    run = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, skipped=True, result=RunResult.SKIPPED
    )
    # A missed week is skipped without the user's skip.
    missed = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY + datetime.timedelta(7), result=RunResult.SKIPPED
    )
    assert (run.skipped, missed.skipped) == (True, False)


def test_results_are_the_known_ones(rotation):
    assert set(RunResult.values) == {
        "placed",
        "skipped",
        "draft_waiting",
        "not_approved",
        "failed",
    }
    rejected(
        "rotation_run_result_valid",
        lambda: RotationRun.objects.create(rotation=rotation, week_start=MONDAY, result="nope"),
    )
    failed = RotationRun.objects.create(
        rotation=rotation,
        week_start=MONDAY,
        result=RunResult.FAILED,
        reason="Weekly plan limit reached.",
    )
    assert failed.reason == "Weekly plan limit reached."


def test_a_run_owns_its_dated_plan_link(rotation, home):
    placed = dated_plan(home)
    run = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, result=RunResult.PLACED, meal_plan=placed
    )
    assert placed.rotation_run == run
    assert not any(field.related_model is RotationRun for field in MealPlan._meta.concrete_fields)
    rejected(
        "rotation_rotationrun_meal_plan_id_key",
        lambda: RotationRun.objects.create(
            rotation=rotation, week_start=MONDAY + datetime.timedelta(7), meal_plan=placed
        ),
    )


def test_runs_use_only_this_households_plans(rotation):
    elsewhere = dated_plan(household("other"))
    with pytest.raises(ValidationError, match="another household"):
        RotationRun.objects.create(rotation=rotation, week_start=MONDAY, meal_plan=elsewhere)
    assert not RotationRun.objects.exists()


def test_deleting_a_dated_plan_keeps_the_weeks_result(rotation, home):
    placed = dated_plan(home)
    run = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, result=RunResult.PLACED, meal_plan=placed
    )
    placed.delete()
    run.refresh_from_db()
    assert (run.meal_plan, run.result) == (None, RunResult.PLACED)


def test_household_delete_removes_its_rotation(rotation, home, plan):
    RotationEntry.objects.create(rotation=rotation, position=0, template=plan)
    RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, result=RunResult.PLACED, meal_plan=dated_plan(home)
    )
    home.delete()
    assert not Rotation.objects.exists()
    assert not RotationEntry.objects.exists()
    assert not RotationRun.objects.exists()


# clean() and save() on partial rows


def test_clean_reports_empty_required_fields():
    with pytest.raises(ValidationError) as error:
        RotationEntry(template=None, prompt="Dinners", days=5, meals=["dinner"]).full_clean()
    assert "rotation" in error.value.message_dict
    with pytest.raises(ValidationError) as error:
        RotationRun().full_clean()
    assert {"rotation", "week_start"} <= set(error.value.message_dict)


def test_a_result_only_save_skips_the_household_check(rotation, home, django_assert_num_queries):
    run = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, result=RunResult.PLACED, meal_plan=dated_plan(home)
    )
    run = RotationRun.objects.get(pk=run.pk)
    run.result = RunResult.FAILED
    with django_assert_num_queries(1):
        run.save(update_fields=["result", "updated_at"])


def test_each_meal_appears_once(rotation):
    rejected(
        "rotation_entry_meals_distinct",
        lambda: callie_row(rotation, 0, meals=["dinner", "lunch", "dinner"]).save(),
    )
    with pytest.raises(ValidationError, match="Each meal appears once"):
        callie_row(rotation, 0, meals=["snack", "snack"]).full_clean()
    row = callie_row(rotation, 0, meals=["breakfast", "lunch", "dinner", "snack"])
    row.full_clean()
    row.save()


# A run's row


def test_a_run_keeps_its_row_after_a_reorder(rotation, plan):
    first = RotationEntry.objects.create(rotation=rotation, position=0, template=plan)
    second = callie_row(rotation, 1)
    second.save()
    run = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, entry=first, result=RunResult.PLACED
    )
    with transaction.atomic():
        RotationEntry.objects.filter(pk=first.pk).update(position=1)
        RotationEntry.objects.filter(pk=second.pk).update(position=0)
    run.refresh_from_db()
    assert run.entry == first
    assert list(first.runs.all()) == [run]


def test_removing_a_row_keeps_its_runs(rotation, plan):
    row = RotationEntry.objects.create(rotation=rotation, position=0, template=plan)
    run = RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY, entry=row, result=RunResult.PLACED
    )
    row.delete()
    run.refresh_from_db()
    assert (run.entry, run.result) == (None, RunResult.PLACED)


def test_a_run_uses_only_its_rotations_rows(rotation):
    elsewhere = Rotation.objects.create(household=household("other"))
    other_row = callie_row(elsewhere, 0)
    other_row.save()
    with pytest.raises(ValidationError, match="another rotation"):
        RotationRun.objects.create(rotation=rotation, week_start=MONDAY, entry=other_row)
    with pytest.raises(ValidationError, match="another rotation"):
        RotationRun(rotation=rotation, week_start=MONDAY, entry=other_row).full_clean()
    assert not RotationRun.objects.exists()
