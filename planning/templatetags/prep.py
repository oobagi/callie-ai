"""Template helpers for the Prep page."""

import re

from django import template
from django.utils.safestring import SafeString, mark_safe

register = template.Library()

_PADDING = re.compile(r"(?<=>)\n|\n(?=\s*<)")


@register.filter(is_safe=True)
def oneline(value):
    """Drop the newlines that components end with, so inline runs keep their punctuation tight
    ("carrot," not "carrot ,")."""
    # Newlines next to a tag are component padding; any other is a line break in typed text,
    # which reads as a space ("Rinse well. Then cook", not "Rinse well.Then cook").
    text = _PADDING.sub("", str(value)).replace("\n", " ")
    return mark_safe(text) if isinstance(value, SafeString) else text
