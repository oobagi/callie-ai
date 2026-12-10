"""Display filters for plan pages.

{% load plans %}
{{ card.next_use|date_range }}   "Nov 16–20", "Nov 30–Dec 4", or "Nov 16"
{{ minutes|duration }}           "About 1h 50m", "About 45m"
{% plan_toasts as toasts %}      this request's messages as toasts, with their Undo or Open
"""

from django import template

from planning.views import _toasts

register = template.Library()


@register.filter
def date_range(use):
    """A NextUse (or anything with `start` and `end` dates) as a short range."""
    if not use:
        return ""
    start, end = use.start, use.end
    if start == end:
        return f"{start:%b} {start.day}"
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


@register.filter
def duration(minutes):
    minutes = int(minutes or 0)
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return f"About {hours}h {rest}m"
    if hours:
        return f"About {hours}h"
    return f"About {rest}m"


@register.filter
def missing_count(tiles):
    """How many equipment tiles the household doesn't have."""
    return sum(1 for tile in tiles if not tile.owned)


@register.simple_tag(takes_context=True)
def plan_toasts(context):
    """Toasts for a page whose view doesn't build them, such as the Planner after a meal edit."""
    return _toasts(context["request"])
