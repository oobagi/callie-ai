"""Rotation week math (docs/schedules.md#how-weeks-are-assigned).

Weeks start on Monday in the household's timezone. Week k counts from `Rotation.started_on` and
uses row k mod the list length; skipped and missed weeks still count, so rows stay tied to dates.
Row dates are computed here and never stored.

Only `household_today` reads a clock. The rest is plain date arithmetic, so DST changes can't
shift a week: a calendar date has no time of day.
"""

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


def entry_for_week(rotation, start, entries=None):
    """The row the week starting `start` uses, or None if the rotation has no rows, was never
    turned on, or starts later. Ignores on/off and skips: callers check those."""
    if rotation.started_on is None:
        return None
    entries = _entries(rotation) if entries is None else entries
    k = week_index(rotation.started_on, start)
    if not entries or k < 0:
        return None
    return entries[k % len(entries)]


@dataclass(frozen=True)
class RowWeek:
    """One row of the Rotation page: the next week it lands (this week counts) and that week's
    run, if any."""

    entry: object
    week_start: datetime.date
    run: object = None

    @property
    def week_end(self):
        return week_end(self.week_start)


def row_weeks(rotation, today):
    """Each row in order with the next week it lands on or after this week.

    `today` is the household's date (`household_today`). A rotation never turned on shows the
    weeks it would get if turned on today.

    After an edit (#44), a row's week k mod length may already have another row's run: that week
    landed before the edit and keeps it, so the row's next week is a cycle later. A row's own run
    from this week on (placed, skipped, failed) stays its week even if the order moved.
    """
    entries = _entries(rotation)
    if not entries:
        return []
    started_on = rotation.started_on or first_week_start(today)
    now = max(week_index(started_on, today), 0)
    count = len(entries)
    runs = {
        run.week_start: run for run in rotation.runs.filter(week_start__gte=started_on + WEEK * now)
    }
    rows = []
    for position, entry in enumerate(entries):
        k = now + (position - now) % count
        while (run := runs.get(started_on + WEEK * k)) is not None and run.entry_id != entry.pk:
            k += count  # landed for another row before an edit
        start = started_on + WEEK * k
        own = [run for run in runs.values() if run.entry_id == entry.pk and run.week_start < start]
        if own:
            run = min(own, key=lambda r: r.week_start)
            start = run.week_start
        rows.append(RowWeek(entry=entry, week_start=start, run=run))
    return rows
