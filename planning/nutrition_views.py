"""Nutrition page (#68): docs/nutrition.md."""

import datetime

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import urlencode

from accounts.models import HouseholdMember
from accounts.profiles import is_you, member_label
from accounts.scoping import get_for_household_or_404, get_household
from planning.models import MealSlot
from planning.services import nutrition
from rotation.services.weeks import WEEK, household_today, week_start

EVERYONE = "everyone"


# A week, its neighbors, and its last day must stay inside what a date can hold.
EARLIEST = datetime.date.min + 2 * WEEK
LATEST = datetime.date.max - 2 * WEEK


def _week_from(value, today):
    """The Monday of the week in `?week=`, or this week's when it's missing, malformed, or too
    near the ends of the calendar to step from."""
    try:
        date = datetime.date.fromisoformat(value)
    except TypeError, ValueError:
        return week_start(today)
    if not EARLIEST <= date <= LATEST:
        return week_start(today)
    return week_start(date)


def _range_label(start):
    end = start + datetime.timedelta(days=6)
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def _week_label(start, this_week):
    weeks = (start - this_week).days // 7
    return {0: "This week", -1: "Last week", 1: "Next week"}.get(
        weeks, f"Week of {start:%b} {start.day}"
    )


def _url(start, eater):
    return (
        f"{reverse('planning:nutrition')}?{urlencode({'week': start.isoformat(), 'eater': eater})}"
    )


def _chart(week):
    """Calories by day: one stacked bar per day, heights relative to the week's biggest day."""
    days = week.days
    peak = max((day.macros.kcal for day in days), default=0)
    bars = []
    for day in days:
        height = day.macros.kcal * 100 / peak if peak else 0
        bars.append(
            {
                "label": f"{day.date:%a}",
                "date": day.date,
                "counted": day.counted,
                "kcal": day.macros.kcal_shown,
                "height": f"{height:.2f}",
                # Top to bottom: fat, protein, carbs, as in the design.
                "segments": list(reversed(day.macros.legend)),
            }
        )
    return bars


def _top_rows(week):
    slot_labels = dict(MealSlot.choices)
    return [
        {
            "version": row.version,
            "meta": ", ".join(slot_labels[slot] for slot in row.slots)
            + " · "
            + ", ".join(f"{day:%a}" for day in row.days),
            "kcal": row.macros.kcal_shown,
        }
        for row in week.top_recipes
    ]


def _partial_note(week):
    if not week.is_partial:
        return ""
    note = f"Counts {week.counted_meals} of {week.total_meals} meals."
    names = week.missing_titles[:2]
    if len(names) == 1:
        note += f" {names[0]} has no nutrition data yet."
    elif names:
        note += f" {names[0]} and {names[1]} have no nutrition data yet."
    return note


def _members(household, user):
    """The household's eaters, the signed-in login's own profile first ("You"), then by name."""
    return sorted(
        HouseholdMember.objects.filter(household=household),
        key=lambda member: (not is_you(member, user), member.name.casefold(), member.pk),
    )


def _eater_row(member, macros, on_meals, user):
    """One eater in the Daily average card (Everyone) or Planner's Today's nutrition."""
    return {
        "member": member,
        "label": member_label(member, user),
        "kcal": macros.kcal_shown if macros else None,
        "split": macros.legend if macros else None,
        "on_meals": on_meals,
    }


def today_rows(household, date, user):
    """Planner's "Today's nutrition": one row per eater on the day's meals, scaled by their
    portion. Empty when none of the day's meals have data, so the card hides instead of
    showing zeros."""
    members = _members(household, user)
    by_eater, _ = nutrition.week_nutrition_by_eater(household, week_start(date), members)
    rows = []
    for member, week in zip(members, by_eater, strict=True):
        meals = [meal for meal in week.meals if meal.meal.date == date]
        if not meals:
            continue
        counted = [meal.macros for meal in meals if meal.has_data]
        total = sum(counted, nutrition.ZERO) if counted else None
        rows.append(_eater_row(member, total, on_meals=True, user=user))
    return rows if any(row["split"] for row in rows) else []


@login_required
def nutrition_page(request):
    household = get_household(request)
    today = household_today(household)
    this_week = week_start(today)
    start = _week_from(request.GET.get("week"), today)
    members = _members(household, request.user)
    if not members:
        raise Http404

    eater_param = request.GET.get("eater", "")
    if eater_param == EVERYONE:
        selected = None
    elif eater_param:
        try:
            selected = get_for_household_or_404(HouseholdMember, household, pk=int(eater_param))
        except ValueError:
            raise Http404 from None
    else:
        selected = members[0]
    eater_key = EVERYONE if selected is None else str(selected.pk)

    by_eater, everyone = nutrition.week_nutrition_by_eater(household, start, members)
    week = everyone if selected is None else by_eater[members.index(selected)]

    # The whole week empty or without data hides the tabs; the other states keep them.
    if not everyone.total_meals:
        state = "nothing_planned"
    elif not everyone.counted_meals:
        state = "no_data"
    elif not week.total_meals:
        state = "not_on_meals"
    elif not week.counted_meals:
        state = "eater_no_data"
    else:
        state = "ready"

    context = {
        "page_title": "Nutrition",
        "nav_section": "nutrition",
        "range_label": _range_label(start),
        "week_label": _week_label(start, this_week),
        "previous_url": _url(start - WEEK, eater_key),
        "next_url": _url(start + WEEK, eater_key),
        "tabs": [
            {
                "label": member_label(member, request.user),
                "url": _url(start, str(member.pk)),
                "selected": member == selected,
            }
            for member in members
        ]
        + [{"label": "Everyone", "url": _url(start, EVERYONE), "selected": selected is None}],
        "state": state,
        "is_everyone": selected is None,
        "is_you": is_you(selected, request.user),
        "selected_name": None if selected is None else selected.name,
        "planner_url": reverse("planning:planner"),
        "place_url": reverse("planning:place"),
        "generate_url": reverse("planning:generate"),
    }
    if state == "ready":
        average = week.daily_average
        context.update(
            average=average,
            average_split=average.legend,
            chart=_chart(week),
            top=_top_rows(week),
            partial_note=_partial_note(week),
        )
        if selected is None:
            context["eater_rows"] = [
                _eater_row(
                    member,
                    eater_week.daily_average,
                    bool(eater_week.total_meals),
                    request.user,
                )
                for member, eater_week in zip(members, by_eater, strict=True)
            ]
    return render(request, "nutrition/page.html", context)
