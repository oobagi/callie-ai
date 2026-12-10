"""Saved plans library (Refs #59): duplicate, favorite, archive, and the list with next use."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounts.models import Household, HouseholdMember
from catalog.models import Recipe, RecipeVersion, hash_content
from planning.models import ChangeSource, MealPlan, PlanState, PlanTemplate, TemplateMeal
from planning.services.edits import Actor, EditError
from planning.services.library import (
    ARCHIVED,
    CALENDAR,
    DRAFTS,
    FAVORITES,
    IN_PLANNER,
    ROTATION,
    Filters,
    InRotation,
    archive_template,
    duplicate_template,
    rename_template,
    saved_plans,
    set_template_favorite,
    unarchive_template,
)
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
# The sample dated plan runs Sun Dec 13 to Sat Dec 19, 2026.
TODAY = SAMPLE_SUNDAY - 3 * DAY  # Thu Dec 10
MONDAY_14 = SAMPLE_SUNDAY + DAY


@pytest.fixture
def sp():
    return sample_plan()


@pytest.fixture
def me(sp):
    return Actor(sp.household.owner, ChangeSource.MANUAL)


@pytest.fixture
def stranger():
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=user, name="Other")
    HouseholdMember.objects.create(household=household, name="Sam", is_owner=True)
    return Actor(user, ChangeSource.MANUAL)


def _template(sp, name, days=1, **flags):
    template = PlanTemplate.objects.create(household=sp.household, name=name, days=days, **flags)
    TemplateMeal.objects.create(
        template=template, recipe_version=sp.versions["red-lentil-soup"], day=0, slot="lunch"
    )
    return template


def _rotation(sp, *templates, on=True, started_on=MONDAY_14):
    rotation = Rotation.objects.create(household=sp.household, is_on=on, started_on=started_on)
    for position, template in enumerate(templates):
        RotationEntry.objects.create(rotation=rotation, position=position, template=template)
    return rotation


def _names(cards):
    return [card.template.name for card in cards]


# Duplicate


def test_duplicate_copies_meals_eaters_and_cook_days(sp, me):
    copy = duplicate_template(sp.template, me)
    assert copy.pk != sp.template.pk
    assert copy.name == "Sample week copy"
    assert (copy.days, copy.cook_days) == (sp.template.days, sp.template.cook_days)
    assert not (copy.is_favorite or copy.is_archived or copy.is_draft or copy.is_hidden)

    def rows(template):
        return [
            (m.recipe_version_id, m.day, m.slot, m.slot_index, m.servings_override,
             sorted(m.eaters.values_list("pk", flat=True)))
            for m in template.meals.order_by("day", "slot", "slot_index")
        ]  # fmt: skip

    assert rows(copy) == rows(sp.template)
    assert sp.template.meals.count() == 13  # source unchanged


def test_duplicate_keeps_a_long_name_inside_the_limit(sp, me):
    sp.template.name = "x" * 120
    sp.template.save(update_fields=["name"])
    copy = duplicate_template(sp.template, me)
    assert len(copy.name) == 120 and copy.name.endswith(" copy")


def test_duplicate_refuses_drafts_and_hidden_plans(sp, me):
    with pytest.raises(EditError):
        duplicate_template(_template(sp, "Draft", is_draft=True), me)
    with pytest.raises(PlanTemplate.DoesNotExist):
        duplicate_template(_template(sp, "", is_hidden=True), me)


def test_another_household_cannot_touch_the_plan(sp, stranger):
    count = PlanTemplate.objects.count()
    for action in (
        lambda: duplicate_template(sp.template, stranger),
        lambda: set_template_favorite(sp.template, False, stranger),
        lambda: rename_template(sp.template, "Mine now", stranger),
        lambda: archive_template(sp.template, stranger),
        lambda: unarchive_template(sp.template, stranger),
    ):
        with pytest.raises(PlanTemplate.DoesNotExist):
            action()
    sp.template.refresh_from_db()
    assert sp.template.is_favorite and not sp.template.is_archived
    assert PlanTemplate.objects.count() == count


# Rename


def test_rename_trims_and_checks_the_name(sp, me):
    assert rename_template(sp.template, "  Weeknight bowls ", me).name == "Weeknight bowls"
    sp.template.refresh_from_db()
    assert (sp.template.name, sp.template.revision) == ("Weeknight bowls", 1)
    for bad in ("", "   ", "x" * 121, None):
        with pytest.raises(EditError):
            rename_template(sp.template, bad, me)
    sp.template.refresh_from_db()
    assert sp.template.name == "Weeknight bowls"


# Favorite


def test_favorite_flips_the_flag_without_a_revision(sp, me):
    assert set_template_favorite(sp.template, False, me).is_favorite is False
    sp.template.refresh_from_db()
    assert (sp.template.is_favorite, sp.template.revision) == (False, 1)
    assert sp.template.changes.count() == 0
    assert set_template_favorite(sp.template, True, me).is_favorite is True


# Archive


def test_archive_and_unarchive(sp, me):
    archive_template(sp.template, me)
    sp.template.refresh_from_db()
    assert sp.template.is_archived
    assert archive_template(sp.template, me).is_archived  # again is a no-op
    unarchive_template(sp.template, me)
    sp.template.refresh_from_db()
    assert not sp.template.is_archived


def test_archive_refuses_a_draft(sp, me):
    with pytest.raises(EditError):
        archive_template(_template(sp, "Draft", is_draft=True), me)


def test_archive_in_rotation_asks_first(sp, me):
    _rotation(sp, sp.template)
    with pytest.raises(InRotation) as error:
        archive_template(sp.template, me)
    assert error.value.rows == 1
    sp.template.refresh_from_db()
    assert not sp.template.is_archived
    assert RotationEntry.objects.count() == 1


def test_archive_in_rotation_removes_its_rows_and_closes_gaps(sp, me):
    other = _template(sp, "Other")
    rotation = _rotation(sp, sp.template, other, sp.template)
    run = RotationRun.objects.create(
        rotation=rotation,
        week_start=MONDAY_14,
        entry=rotation.entries.get(position=0),
        result=RunResult.PLACED,
        meal_plan=sp.plan,
    )
    archive_template(sp.template, me, remove_from_rotation=True)
    sp.template.refresh_from_db()
    assert sp.template.is_archived
    assert list(rotation.entries.values_list("position", "template")) == [(0, other.pk)]
    rotation.refresh_from_db()
    assert rotation.is_on
    run.refresh_from_db()
    assert run.entry is None and run.meal_plan == sp.plan  # placed weeks stay
    assert MealPlan.objects.get(pk=sp.plan.pk).state == PlanState.UPCOMING


def test_archive_turns_the_rotation_off_when_it_empties(sp, me):
    rotation = _rotation(sp, sp.template)
    archive_template(sp.template, me, remove_from_rotation=True)
    rotation.refresh_from_db()
    assert not rotation.is_on and rotation.started_on == MONDAY_14
    assert not rotation.entries.exists()


# List


def test_list_shows_what_a_card_needs(sp):
    [card] = saved_plans(sp.household, today=TODAY)
    assert card.template == sp.template
    assert card.meal_count == 13 and card.meal_label == "13 meals"
    assert card.people == 3
    assert card.servings == sum(
        (m.servings_override or sum((e.portion_size for e in m.eaters.all()), Decimal(0)))
        for m in sp.template.meals.prefetch_related("eaters")
    )
    assert card.slots == ("dinner", "lunch", "snack")
    assert len(card.recipe_versions) == len(set(card.recipe_versions)) > 3
    assert not card.is_draft and not card.in_rotation and not card.breaks_restrictions


def test_meal_label_names_a_single_slot(sp):
    lunches = _template(sp, "Lunches", days=2)
    TemplateMeal.objects.create(
        template=lunches, recipe_version=sp.versions["tuna-pasta-salad"], day=1, slot="lunch"
    )
    one = _template(sp, "One")
    cards = {card.template.name: card for card in saved_plans(sp.household, today=TODAY)}
    assert cards["Lunches"].meal_label == "2 lunches"
    assert cards[one.name].meal_label == "1 lunch"


def test_list_leaves_out_hidden_and_archived_plans_and_keeps_drafts(sp):
    _template(sp, "", is_hidden=True)
    _template(sp, "Old", is_archived=True)
    _template(sp, "Draft", is_draft=True)
    assert _names(saved_plans(sp.household, today=TODAY)) == ["Sample week", "Draft"]
    assert _names(saved_plans(sp.household, Filters(view=ARCHIVED), today=TODAY)) == ["Old"]
    drafts = saved_plans(sp.household, Filters(view=DRAFTS), today=TODAY)
    assert _names(drafts) == ["Draft"] and drafts[0].is_draft


def test_list_puts_favorites_first_and_filters_them(sp):
    _template(sp, "Apple")
    _template(sp, "Zucchini", is_favorite=True)
    assert _names(saved_plans(sp.household, today=TODAY)) == ["Sample week", "Zucchini", "Apple"]
    favorites = saved_plans(sp.household, Filters(view=FAVORITES), today=TODAY)
    assert _names(favorites) == ["Sample week", "Zucchini"]


def test_list_only_shows_the_households_plans(sp, stranger):
    household = Household.objects.get(owner=stranger.user)
    PlanTemplate.objects.create(household=household, name="Theirs", days=1)
    assert _names(saved_plans(sp.household, today=TODAY)) == ["Sample week"]
    assert _names(saved_plans(household, today=TODAY)) == ["Theirs"]


def test_search_matches_name_or_cuisine(sp):
    recipe = Recipe.objects.create(slug="pad-thai", kind="dish", provenance_source="original")
    version = RecipeVersion.objects.create(
        recipe=recipe,
        number=1,
        title="Pad thai",
        yield_amount=Decimal(2),
        yield_unit="count",
        storage_rule=sp.rice.storage_rule,
        cuisine_tags=["Thai"],
        content_hash=hash_content("Pad thai"),
    )
    version.seal()
    noodles = PlanTemplate.objects.create(household=sp.household, name="Noodle night", days=1)
    TemplateMeal.objects.create(template=noodles, recipe_version=version, day=0, slot="dinner")

    def search(query):
        return _names(saved_plans(sp.household, Filters(query=query), today=TODAY))

    assert search("thai") == ["Noodle night"]
    assert search("SAMPLE") == ["Sample week"]
    assert search("nothing") == []


def test_filters_read_a_query_dict():
    assert Filters.from_mapping({"q": "  bowls ", "view": "drafts"}) == Filters("bowls", DRAFTS)
    assert Filters.from_mapping({"view": "nope"}) == Filters()
    assert Filters.from_mapping(None) == Filters()


def test_next_use_on_the_calendar(sp):
    [card] = saved_plans(sp.household, today=TODAY)
    assert card.in_planner
    assert card.next_use.where == CALENDAR and card.next_use.plan == sp.plan
    assert (card.next_use.start, card.next_use.end) == (SAMPLE_SUNDAY, SAMPLE_SUNDAY + 6 * DAY)
    # The last day still counts; the day after, it's over.
    assert saved_plans(sp.household, today=SAMPLE_SUNDAY + 6 * DAY)[0].in_planner
    assert saved_plans(sp.household, today=SAMPLE_SUNDAY + 7 * DAY)[0].next_use is None


def test_removed_plans_are_not_a_next_use(sp):
    sp.plan.state = PlanState.REMOVED
    sp.plan.save(update_fields=["state"])
    [card] = saved_plans(sp.household, today=TODAY)
    assert card.next_use is None and not card.in_planner
    assert saved_plans(sp.household, Filters(view=IN_PLANNER), today=TODAY) == []


def test_in_planner_filter(sp):
    _template(sp, "Unplaced")
    assert _names(saved_plans(sp.household, Filters(view=IN_PLANNER), today=TODAY)) == [
        "Sample week"
    ]


def test_next_use_in_the_rotation(sp):
    lunches = _template(sp, "Lunches", days=3)
    _rotation(sp, lunches, sp.template)
    cards = {card.template.name: card for card in saved_plans(sp.household, today=TODAY)}
    use = cards["Lunches"].next_use
    assert (use.where, use.start, use.end) == (ROTATION, MONDAY_14, MONDAY_14 + 2 * DAY)
    assert cards["Lunches"].in_rotation and not cards["Lunches"].in_planner
    # The calendar use (Dec 13) comes before its rotation week (Dec 21).
    assert cards["Sample week"].next_use.where == CALENDAR
    assert cards["Sample week"].in_rotation


def test_a_rotation_week_with_a_run_rolls_to_the_next_cycle(sp):
    lunches = _template(sp, "Lunches", days=3)
    dinners = _template(sp, "Dinners")
    rotation = _rotation(sp, lunches, dinners)
    RotationRun.objects.create(
        rotation=rotation, week_start=MONDAY_14, skipped=True, result=RunResult.SKIPPED
    )
    cards = {c.template.name: c for c in saved_plans(sp.household, today=TODAY)}
    # Two rows, so a skipped Dec 14 comes back two weeks later.
    use = cards["Lunches"].next_use
    assert (use.where, use.start, use.end) == (ROTATION, MONDAY_14 + 14 * DAY, MONDAY_14 + 16 * DAY)
    assert cards["Dinners"].next_use.start == MONDAY_14 + 7 * DAY


def test_an_off_rotation_is_not_a_next_use(sp):
    lunches = _template(sp, "Lunches")
    _rotation(sp, lunches, on=False)
    [card] = [c for c in saved_plans(sp.household, today=TODAY) if c.template == lunches]
    assert card.next_use is None and card.in_rotation


def test_today_defaults_to_the_households_date(sp, monkeypatch):
    # 3 AM UTC on Sun Dec 20 is still Sat Dec 19, the plan's last day, in Los Angeles.
    sp.household.timezone = "America/Los_Angeles"
    sp.household.save(update_fields=["timezone"])
    now = datetime.datetime(2026, 12, 20, 3, tzinfo=datetime.UTC)
    monkeypatch.setattr("rotation.services.weeks.timezone.now", lambda: now)
    assert saved_plans(sp.household)[0].in_planner
    sp.household.timezone = "UTC"
    sp.household.save(update_fields=["timezone"])
    assert not saved_plans(sp.household)[0].in_planner


def test_the_list_runs_a_fixed_number_of_queries(sp):
    def count():
        with CaptureQueriesContext(connection) as queries:
            saved_plans(sp.household, today=TODAY)
        return len(queries)

    _rotation(sp, _template(sp, "Plan 0"))
    _template(sp, "Plan 1")
    few = count()
    for number in range(2, 12):
        meal = _template(sp, f"Plan {number}").meals.get()
        meal.eaters.set(sp.members.values())
    assert count() == few


def test_warning_badge_for_plans_that_break_restrictions(sp):
    max_ = sp.members["max"]
    max_.diet = [{"name": "Vegetarian", "firm": True, "custom": False}]
    max_.save(update_fields=["diet"])
    [card] = saved_plans(sp.household, today=TODAY)
    assert card.breaks_restrictions
