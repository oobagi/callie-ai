"""Template helpers for the Prep page."""

from django import template
from django.utils.safestring import SafeString, mark_safe

register = template.Library()


@register.filter(is_safe=True)
def oneline(value):
    """Drop the newlines that components end with, so inline runs keep their punctuation tight
    ("carrot," not "carrot ,")."""
    text = str(value).replace("\n", "")
    return mark_safe(text) if isinstance(value, SafeString) else text
