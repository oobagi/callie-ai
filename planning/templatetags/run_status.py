"""The household's plan run in the shell and inline (#223). See planning/views_run_status.py.

{% load run_status %}
{% run_status_pill %}              the shell's pill and the page's one poller (base.html)
{% run_status_pill "planner" %}    on a page that shows the run inline, so the pill hides there
{% run_status_banner "planner" %}  the inline banner (Planner, Saved plans, Rotation)
"""

from django import template

from planning.views_run_status import run_status_for

register = template.Library()


def _context(context, surface, oob=False):
    request = context["request"]
    return {
        "run_status": run_status_for(request),
        "surface": surface,
        "page_path": request.path,
        "page_url": request.get_full_path(),
        "csrf_token": context.get("csrf_token"),
        "oob": oob,
    }


@register.inclusion_tag("generate/_run_pill.html", takes_context=True)
def run_status_pill(context, surface=""):
    return _context(context, surface)


@register.inclusion_tag("generate/_run_banner.html", takes_context=True)
def run_status_banner(context, surface):
    return _context(context, surface)
