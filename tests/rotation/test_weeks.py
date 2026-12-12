"""Rotation week math (#41): Monday weeks in the household timezone, row k mod length, and the
dates each row shows (docs/schedules.md#how-weeks-are-assigned)."""

import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model

from accounts.models import Household
from planning.models import PlanTemplate
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.weeks import (
    entry_for_week,
    first_week_start,
    household_today,
    row_weeks,
    week_end,
    week_index,
    week_start,
)

D = datetime.date
UTC = datetime.UTC


def at(text):
    return datetime.datetime.fromisoformat(text).replace(tzinfo=UTC)


def weeks_from(start, count):
    return [start + datetime.timedelta(weeks=k) for k in range(count)]


# Pure functions


@pytest.mark.parametrize(
    ("day", "monday"),
    [
        (D(2026, 12, 14), D(2026, 12, 14)),  # Monday
        (D(2026, 12, 16), D(2026, 12, 14)),
        (D(2026, 12, 20), D(2026, 12, 14)),  # Sunday ends the week
        (D(2027, 1, 1), D(2026, 12, 28)),  # year boundary
        (D(2027, 1, 3), D(2026, 12, 28)),
        (D(2027, 1, 4), D(2027, 1, 4)),
        (D(2028, 2, 29), D(2028, 2, 28)),  # leap day
        (D(2026, 3, 8), D(2026, 3, 2)),  # US clocks spring forward
        (D(2026, 11, 1), D(2026, 10, 26)),  # US clocks fall back
    ],
)
def test_weeks_start_on_monday(day, monday):
    assert week_start(day) == monday
    assert week_end(monday) == monday + datetime.timedelta(days=6)


@pytest.mark.parametrize(
    ("tz", "now", "today"),
    [
        # Los Angeles, spring forward on Sun Mar 8 2026 at 10:00 UTC.
        ("America/Los_Angeles", "2026-03-09T07:59:00", D(2026, 3, 9)),  # 00:59 PDT Monday
        ("America/Los_Angeles", "2026-03-09T06:59:00", D(2026, 3, 8)),  # 23:59 PDT Sunday
        ("America/Los_Angeles", "2026-03-02T07:59:00", D(2026, 3, 1)),  # 23:59 PST Sunday
        ("America/Los_Angeles", "2026-03-02T08:00:00", D(2026, 3, 2)),  # 00:00 PST Monday
        # Fall back on Sun Nov 1 2026 at 09:00 UTC: Sunday has 25 hours.
        ("America/Los_Angeles", "2026-11-02T07:59:00", D(2026, 11, 1)),  # 23:59 PST Sunday
        ("America/Los_Angeles", "2026-11-02T08:00:00", D(2026, 11, 2)),  # 00:00 PST Monday
        # London springs forward on Sun Mar 29 2026.
        ("Europe/London", "2026-03-29T22:59:00", D(2026, 3, 29)),  # 23:59 BST Sunday
        ("Europe/London", "2026-03-29T23:00:00", D(2026, 3, 30)),  # 00:00 BST Monday
        # Auckland is ahead of UTC: the new year and its Friday start early.
        ("Pacific/Auckland", "2026-12-31T10:59:00", D(2026, 12, 31)),
        ("Pacific/Auckland", "2026-12-31T11:00:00", D(2027, 1, 1)),
        # Same instant, different households, different weeks.
        ("Pacific/Auckland", "2027-01-03T11:30:00", D(2027, 1, 4)),  # Monday there
        ("America/Los_Angeles", "2027-01-03T11:30:00", D(2027, 1, 3)),  # Sunday here
        ("UTC", "2026-12-31T23:59:59", D(2026, 12, 31)),
    ],
)
def test_today_is_the_households_date(tz, now, today):
    home = SimpleNamespace(timezone=tz)
    assert household_today(home, at(now)) == today


def test_the_same_instant_lands_in_different_weeks_by_timezone():
    now = at("2027-01-03T11:30:00")
    auckland = household_today(SimpleNamespace(timezone="Pacific/Auckland"), now)
    los_angeles = household_today(SimpleNamespace(timezone="America/Los_Angeles"), now)
    assert week_start(auckland) == D(2027, 1, 4)
    assert week_start(los_angeles) == D(2026, 12, 28)


def test_today_defaults_to_now():
    home = SimpleNamespace(timezone="America/Los_Angeles")
    expected = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).date()
    assert household_today(home) in {expected, expected - datetime.timedelta(days=1)}


@pytest.mark.parametrize(
    ("today", "first"),
    [
        (D(2026, 12, 9), D(2026, 12, 14)),  # Wednesday: next Monday
        (D(2026, 12, 13), D(2026, 12, 14)),  # Sunday: tomorrow
        (D(2026, 12, 14), D(2026, 12, 21)),  # Monday: this week has started
        (D(2026, 12, 31), D(2027, 1, 4)),  # over the new year
    ],
)
def test_turning_on_starts_with_next_mondays_week(today, first):
    assert first_week_start(today) == first


@pytest.mark.parametrize(
    ("started_on", "day", "k"),
    [
        (D(2026, 12, 14), D(2026, 12, 14), 0),
        (D(2026, 12, 14), D(2026, 12, 20), 0),
        (D(2026, 12, 14), D(2026, 12, 21), 1),
        (D(2026, 12, 14), D(2026, 12, 13), -1),
        # Across US fall back and the new year: Oct 26 to Jan 4 is ten weeks.
        (D(2026, 10, 26), D(2027, 1, 6), 10),
        # 2026 has an ISO week 53 (Dec 28); the count doesn't care.
        (D(2026, 12, 21), D(2027, 1, 4), 2),
        # Across US spring forward.
        (D(2026, 3, 2), D(2026, 3, 16), 2),
    ],
)
def test_week_index_counts_whole_weeks(started_on, day, k):
    assert week_index(started_on, day) == k


# With rows

STARTED = D(2026, 12, 14)


@pytest.fixture
def home(db):
    user = get_user_model().objects.create_user(username="home", email="home@example.com")
    return Household.objects.create(owner=user, timezone="America/Los_Angeles")


@pytest.fixture
def rotation(home):
    return Rotation.objects.create(household=home, is_on=True, started_on=STARTED)


def add_rows(rotation, *names):
    rows = []
    for position, name in enumerate(names):
        template = PlanTemplate.objects.create(household=rotation.household, name=name, days=7)
        rows.append(
            RotationEntry.objects.create(rotation=rotation, position=position, template=template)
        )
    return rows


def names(rows):
    return [row.template.name for row in rows]


def test_rows_a_a_b_repeat_a_a_b(rotation):
    add_rows(rotation, "A", "A", "B")
    weeks = weeks_from(STARTED, 6)
    assert names(entry_for_week(rotation, week) for week in weeks) == list("AABAAB")


def test_any_day_maps_to_its_weeks_row(rotation):
    a, b = add_rows(rotation, "A", "B")
    assert entry_for_week(rotation, D(2026, 12, 20)) == a  # Sunday of week 0
    assert entry_for_week(rotation, D(2026, 12, 23)) == b  # Wednesday of week 1


def test_weeks_follow_the_row_order(rotation):
    rows = add_rows(rotation, "A", "B", "C")
    rows[0].position, rows[2].position = 2, 0
    for row in (rows[0], rows[2]):
        RotationEntry.objects.filter(pk=row.pk).update(position=row.position)
    weeks = weeks_from(STARTED, 3)
    assert names(entry_for_week(rotation, week) for week in weeks) == list("CBA")


def test_skipped_weeks_still_count(rotation):
    add_rows(rotation, "A", "B")
    RotationRun.objects.create(
        rotation=rotation, week_start=STARTED, skipped=True, result=RunResult.SKIPPED
    )
    weeks = weeks_from(STARTED, 4)
    assert names(entry_for_week(rotation, week) for week in weeks) == list("ABAB")


def test_counting_crosses_the_new_year_and_dst(rotation):
    rotation.started_on = D(2026, 10, 26)
    rotation.save()
    add_rows(rotation, "A", "B", "C")
    # Ten weeks in, across fall back and Jan 1: 10 mod 3 is row 1.
    assert entry_for_week(rotation, D(2027, 1, 4)).template.name == "B"


def test_no_row_before_start_or_without_rows(rotation, home):
    assert entry_for_week(rotation, STARTED) is None
    add_rows(rotation, "A")
    assert entry_for_week(rotation, STARTED - datetime.timedelta(days=1)) is None
    never = Rotation(household=home, started_on=None)
    assert entry_for_week(never, STARTED) is None


def test_off_weeks_keep_their_rows(rotation):
    add_rows(rotation, "A", "B")
    rotation.is_on = False
    rotation.save()
    assert entry_for_week(rotation, STARTED + datetime.timedelta(weeks=3)).template.name == "B"


def test_row_weeks_show_each_rows_next_week(rotation):
    a1, a2, b = add_rows(rotation, "A", "A", "B")
    today = D(2027, 1, 13)  # a Wednesday in week 4, which uses row 4 mod 3 = 1
    rows = row_weeks(rotation, today)
    assert [row.entry for row in rows] == [a1, a2, b]
    assert [row.week_start for row in rows] == [D(2027, 1, 25), D(2027, 1, 11), D(2027, 1, 18)]
    assert rows[1].week_end == D(2027, 1, 17)


def test_row_weeks_carry_that_weeks_run(rotation):
    a, _b = add_rows(rotation, "A", "B")
    this_week = RotationRun.objects.create(
        rotation=rotation, week_start=STARTED, entry=a, result=RunResult.PLACED
    )
    RotationRun.objects.create(
        rotation=rotation,
        week_start=STARTED - datetime.timedelta(weeks=1),
        result=RunResult.SKIPPED,
    )
    rows = row_weeks(rotation, D(2026, 12, 16))
    assert [row.run for row in rows] == [this_week, None]


def test_row_weeks_before_the_first_week(rotation):
    add_rows(rotation, "A", "B")
    rows = row_weeks(rotation, D(2026, 12, 9))
    assert [row.week_start for row in rows] == [D(2026, 12, 14), D(2026, 12, 21)]


def test_row_weeks_cross_the_new_year(rotation):
    add_rows(rotation, "A", "B", "C")
    rows = row_weeks(rotation, D(2026, 12, 31))  # week 2
    assert [row.week_start for row in rows] == [D(2027, 1, 4), D(2027, 1, 11), D(2026, 12, 28)]


def test_a_rotation_never_turned_on_shows_the_weeks_it_would_get(home):
    rotation = Rotation.objects.create(household=home)
    add_rows(rotation, "A", "B")
    rows = row_weeks(rotation, D(2026, 12, 9))
    assert [row.week_start for row in rows] == [D(2026, 12, 14), D(2026, 12, 21)]


def test_no_rows_no_weeks(rotation):
    assert row_weeks(rotation, D(2026, 12, 16)) == []
