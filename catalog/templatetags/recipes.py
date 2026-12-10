"""Small display helpers for the recipes pages."""

from django import template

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
