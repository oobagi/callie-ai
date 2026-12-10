"""Rotation week math (docs/schedules.md#how-weeks-are-assigned).

Weeks start on Monday in the household's timezone. Week k counts from `Rotation.started_on` and
uses row k mod the list length; skipped and missed weeks still count, so rows stay tied to dates.
Row dates are computed here and never stored.

Only `household_today` reads a clock. The rest is plain date arithmetic, so DST changes can't
shift a week: a calendar date has no time of day.
"""

import copy
import datetime
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from django.utils import timezone

WEEK = datetime.timedelta(days=7)


def household_today(household, now=None):
    """Today's date where the household lives. `now` is an aware datetime (default: now)."""
    now = now or timezone.now()
    return now.astimezone(ZoneInfo(household.timezone)).date()


def week_start(day):
    """The Monday on or before `day`."""
    return day - datetime.timedelta(days=day.weekday())


def week_end(start):
    """The Sunday that ends the week starting `start`."""
    return start + datetime.timedelta(days=6)


def first_week_start(today):
    """The week a rotation turned on for the first time `today` starts with: next Monday's.

    On a Monday that is a week out, since today's week has already started.
    """
    return week_start(today) + WEEK


def week_index(started_on, start):
    """Which week of the rotation `start` is (0 for the first). Negative before it starts."""
    return (week_start(start) - started_on).days // 7


def _entries(rotation):
    return list(rotation.entries.order_by("position", "id"))


def row_position(rotation, start, count):
    """Which row (0 to `count` - 1) the week starting `start` uses, or None before the rotation
    starts. Week k uses row k mod `count`; from `anchor_week` on, weeks follow on from
    `anchor_position` instead (set by a row edit, #44)."""
    if rotation.started_on is None or count == 0:
        return None
    start = week_start(start)
    if start < rotation.started_on:
        return None
    if rotation.anchor_week is not None and start >= rotation.anchor_week:
        return (rotation.anchor_position + week_index(rotation.anchor_week, start)) % count
    return week_index(rotation.started_on, start) % count


def entry_for_week(rotation, start, entries=None):
    """The row the week starting `start` uses, or None if the rotation has no rows, was never
    turned on, or starts later. Ignores on/off and skips: callers check those."""
    if rotation.started_on is None:
        return None
    entries = _entries(rotation) if entries is None else entries
    position = row_position(rotation, start, len(entries))
    return None if position is None else entries[position]


@dataclass(frozen=True)
class RowWeek:
    """One row of the Rotation page: the next week it lands (this week counts) and that week's
    run, if any. `next_open` is the row's next week without a run: where it lands next if the
    shown week already has one (placed, skipped, failed)."""

    entry: object
    week_start: datetime.date
    run: object = None
    next_open: datetime.date | None = None

    @property
    def week_end(self):
        return week_end(self.week_start)


def row_weeks(rotation, today):
    """Each row in order with the next week it lands on or after this week.

    `today` is the household's date (`household_today`). A rotation never turned on shows the
    weeks it would get if turned on today. A row's own run from this week on (placed, skipped,
    failed) is its week. Otherwise it is the first week from this week on that has no run and
    maps to the row; a week with another row's run landed before an edit and keeps it.
    """
    entries = _entries(rotation)
    if not entries:
        return []
    if rotation.started_on is None:
        rotation = copy.copy(rotation)
        rotation.started_on = first_week_start(today)
    first = max(week_start(today), rotation.started_on)
    runs = {run.week_start: run for run in rotation.runs.filter(week_start__gte=first)}
    count = len(entries)
    open_weeks = {}
    start = first
    # Every `count` weeks without a run cover each row once, so this ends.
    for _ in range(count * (len(runs) + 2)):
        if len(open_weeks) == count:
            break
        if start not in runs:
            entry = entries[row_position(rotation, start, count)]
            open_weeks.setdefault(entry.pk, start)
        start += WEEK
    rows = []
    for entry in entries:
        free = open_weeks.get(entry.pk)
        own = [run for run in runs.values() if run.entry_id == entry.pk]
        run = min(own, key=lambda r: r.week_start, default=None)
        if run is not None and (free is None or run.week_start < free):
            rows.append(RowWeek(entry=entry, week_start=run.week_start, run=run, next_open=free))
        else:
            rows.append(RowWeek(entry=entry, week_start=free, next_open=free))
    return rows
