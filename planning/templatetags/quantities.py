"""Display tag for stored quantities.

    {% load quantities %}
    {% quantity line.amount line.dimension %}
    {% quantity some_quantity %}

Reads `display_units` ("metric" or "us") from the template context and falls
back to metric when it is missing or unknown.
"""

from django import template

from planning.services.quantities import METRIC, UNIT_SYSTEMS, Quantity, format_quantity

register = template.Library()


@register.simple_tag(takes_context=True)
def quantity(context, amount, dimension=None):
    units = context.get("display_units") or METRIC
    if units not in UNIT_SYSTEMS:
        units = METRIC
    if isinstance(amount, Quantity):
        return amount.format(units)
    return format_quantity(amount, dimension, units)
