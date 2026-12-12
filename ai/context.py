"""Page context for a Callie message (docs/ai.md#the-agent).

Each message carries what the user is looking at: the page and the IDs on screen. Python checks
every ID against the household before the turn starts and drops any that fail; the rest reach the
model only as hints. Context never grants access: tools look every ID up again.
"""

import datetime
import re
from typing import Any

from accounts.models import Household
from catalog.models import Recipe
from planning.models import Meal, MealPlan, PlanTemplate

PAGE = re.compile(r"[a-z][a-z_-]{0,39}")

# Context key -> how to find that ID inside the household.
IDS = {
    "plan": lambda household: MealPlan.objects.filter(household=household),
    "saved_plan": lambda household: PlanTemplate.objects.filter(household=household),
    "meal": lambda household: Meal.objects.filter(plan__household=household),
    "recipe": lambda household: Recipe.objects.visible_to(household),
}


def _as_id(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except TypeError, ValueError:
        return None
    return number if 0 < number < 2**63 else None


def clean_context(household: Household, raw: Any) -> dict:
    """The page context with only what checks out: a page name, a date, and IDs this household
    can see. Unknown keys, malformed values, and other households' IDs are dropped."""
    if not isinstance(raw, dict):
        return {}
    context = {}
    page = raw.get("page")
    if isinstance(page, str) and PAGE.fullmatch(page):
        context["page"] = page
    day = raw.get("date")
    if isinstance(day, str):
        try:
            context["date"] = datetime.date.fromisoformat(day).isoformat()
        except ValueError:
            pass
    for key, visible in IDS.items():
        pk = _as_id(raw.get(key))
        if pk is not None and visible(household).filter(pk=pk).exists():
            context[key] = pk
    return context


def context_hint(context: dict) -> str:
    """The checked context as an instruction for this turn's model."""
    if not context:
        return ""
    parts = ", ".join(f"{key}={value}" for key, value in context.items())
    return (
        f"The user is looking at: {parts}. These are hints for words like 'this' or 'today'; "
        "read details with your tools."
    )
