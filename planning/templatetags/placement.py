"""Calendar placement (#60) helpers for pages with a Place button.

{% load placement %}
{% place_toasts %}   the page's toasts, with View and Undo on "Placed on Nov 23–27"
"""

from django import template

from planning.views import _toasts

register = template.Library()


@register.inclusion_tag("plans/_toasts.html", takes_context=True)
def place_toasts(context):
    request = context["request"]
    return {"toasts": _toasts(request), "request": request, "csrf_token": context.get("csrf_token")}
