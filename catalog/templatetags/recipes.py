"""Small display helpers for the recipes pages."""

from functools import lru_cache

from django import template
from django.contrib.staticfiles import finders

register = template.Library()

DIMENSION_FOR_UNIT = {"g": "mass", "mL": "volume", "count": "count"}


@register.filter
def unit_dimension(unit):
    """The quantity dimension for a stored unit: "g" is mass, "mL" volume, "count" count."""
    return DIMENSION_FOR_UNIT.get(unit, "count")


@register.filter
def keeps_for(days):
    """Fridge or freezer time in plain words: "4 days", "2 months"."""
    if days is None:
        return ""
    days = int(days)
    if days >= 30 and days % 30 == 0:
        months = days // 30
        return f"{months} month{'s' if months != 1 else ''}"
    return f"{days} day{'s' if days != 1 else ''}"


@register.filter
@lru_cache(maxsize=64)
def equipment_image(slug):
    """Static PNG for a catalog slug, or no picture for an unillustrated custom tool."""
    path = f"img/equipment/{slug}.png"
    return path if finders.find(path) else ""
