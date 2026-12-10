"""Nutrition page (#68): docs/nutrition.md."""

import datetime

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import urlencode

from accounts.models import HouseholdMember
from accounts.scoping import get_for_household_or_404, get_household
from planning.models import MealSlot
from planning.services import nutrition
from rotation.services.weeks import WEEK, household_today, week_start

EVERYONE = "everyone"


def _week_from(value, today):
    """The Monday of the week in `?week=`, or this week's when it's missing or malformed."""
    try:
        return week_start(datetime.date.fromisoformat(value))
    except TypeError, ValueError:
        return week_start(today)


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


def _member_label(member):
    return "You" if member.is_owner else member.name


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
            "kind": row.version.recipe.kind,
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


@login_required
def nutrition_page(request):
    household = get_household(request)
    today = household_today(household)
    this_week = week_start(today)
    start = _week_from(request.GET.get("week"), today)
    members = sorted(
        HouseholdMember.objects.filter(household=household),
        key=lambda member: (not member.is_owner, member.name.casefold(), member.pk),
    )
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

    if not everyone.total_meals:
        state = "nothing_planned"
    elif not week.total_meals:
        state = "not_on_meals"
    elif not week.counted_meals:
        state = "no_data"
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
                "label": _member_label(member),
                "url": _url(start, str(member.pk)),
                "selected": member == selected,
            }
            for member in members
        ]
        + [{"label": "Everyone", "url": _url(start, EVERYONE), "selected": selected is None}],
        "state": state,
        "is_everyone": selected is None,
        "selected_label": "Everyone" if selected is None else _member_label(selected),
        "planner_url": reverse("planning:planner"),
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
                {
                    "member": member,
                    "label": _member_label(member),
                    "average": eater_week.daily_average,
                    "split": eater_week.daily_average.legend if eater_week.daily_average else None,
                    "on_meals": bool(eater_week.total_meals),
                }
                for member, eater_week in zip(members, by_eater, strict=True)
            ]
    return render(request, "nutrition/page.html", context)
