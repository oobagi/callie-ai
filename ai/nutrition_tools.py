"""Callie's nutrition tool (#31b, docs/nutrition.md): `read_nutrition` returns what the
Nutrition page computes for a week, per eater and for Everyone. The numbers come from
`planning.services.nutrition`; Callie never estimates its own.
"""

from __future__ import annotations

import datetime
from typing import Annotated

from pydantic import Field
from pydantic_ai import RunContext

from accounts.models import HouseholdMember
from accounts.profiles import member_label
from planning.models import MealSlot
from planning.nutrition_views import (
    EARLIEST,
    LATEST,
    _members,
    _partial_note,
    _range_label,
)
from planning.services import nutrition
from planning.services.edits import EditError
from rotation.services.weeks import week_start

from .plan_tools import _today
from .tools import CallieDeps, Step, callie_tools, owned, reads, service

MAX_TOP = 5
SOURCE = "Estimates from USDA FoodData Central ingredient data. Not medical advice."


def _week(value: str | None, today: datetime.date) -> datetime.date:
    """The Monday of the week holding `value`, or this week's. A bad date is refused, where the
    page falls back to this week."""
    if not value:
        return week_start(today)
    try:
        date = datetime.date.fromisoformat(value.strip())
    except ValueError:
        raise EditError("Give a date in the week, like 2026-12-14.") from None
    if not EARLIEST <= date <= LATEST:
        raise EditError("That date is too far off. Pick a week near today.")
    return week_start(date)


def _macros(macros: nutrition.Macros | None) -> dict | None:
    """Rounded as the page shows them: kcal to 10, grams to 1, percent of macro calories."""
    if macros is None:
        return None
    return {
        "kcal": macros.kcal_shown,
        **{f"{key}_g": grams for key, grams in macros.grams_shown.items()},
        "percent": macros.percents_shown,
    }


def _view(week: nutrition.WeekNutrition, member: HouseholdMember | None, actor) -> dict:
    slots = dict(MealSlot.choices)
    view = {
        # The page's tab label ("You" for whoever is chatting), and the member's own name.
        "eater": "Everyone" if member is None else member_label(member, actor),
        "name": None if member is None else member.name,
        "member_id": None if member is None else member.pk,
        "meals": week.total_meals,
        "counted_meals": week.counted_meals,
        "daily_average": _macros(week.daily_average),
        "highest_in_calories": [
            {
                "title": row.version.title,
                "meals": [slots[slot] for slot in row.slots],
                "days": [f"{day:%a}" for day in row.days],
                "kcal": row.macros.kcal_shown,
            }
            for row in week.top_recipes[:MAX_TOP]
        ],
    }
    if member is not None:
        # The page charts calories by day for an eater, not for Everyone.
        view["days"] = [
            {"date": day.date.isoformat(), **_macros(day.macros)}
            for day in week.days
            if day.counted
        ]
    if note := _partial_note(week):
        view["note"] = note
    if not week.total_meals:
        view["note"] = "Not on any meals this week."
    elif not week.counted_meals:
        view["note"] = "No nutrition data for these meals yet."
    return view


@reads(callie_tools)
async def read_nutrition(
    ctx: RunContext[CallieDeps],
    week: Annotated[
        str | None, Field(description="Any date in the week (2026-12-14); default this week.")
    ] = None,
    member_id: Annotated[
        int | None,
        Field(description="One eater's member ID from read_household, or null for every eater."),
    ] = None,
) -> Step:
    """Estimated calories, carbs, protein, and fat for a Monday to Sunday week of dated meals, as
    the Nutrition page shows them: each eater's daily average, calories by day, and highest
    calorie recipes, plus Everyone in household totals. Quote these numbers; never estimate."""
    household, actor = ctx.deps.household, ctx.deps.actor
    one = None if member_id is None else await owned(ctx, HouseholdMember, pk=member_id)

    def read():
        start = _week(week, _today(household))
        members = [one] if one else _members(household, actor)
        by_eater, everyone = nutrition.week_nutrition_by_eater(household, start, members)
        data = {
            "week": _range_label(start),
            "week_start": start.isoformat(),
            "week_end": (start + datetime.timedelta(days=6)).isoformat(),
            "source": SOURCE,
        }
        if not everyone.total_meals:
            data["note"] = "Nothing planned this week."
            return data
        if not everyone.counted_meals:
            data["note"] = "No nutrition data for this week yet."
            return data
        data["eaters"] = [
            _view(eater_week, member, actor)
            for member, eater_week in zip(members, by_eater, strict=True)
        ]
        if one is None:
            data["everyone"] = _view(everyone, None, actor)
        return data

    data = await service(read)
    return Step(summary=f"Read nutrition for {data['week']}", data=data)
