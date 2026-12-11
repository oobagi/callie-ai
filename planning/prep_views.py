"""Prep page (#39): one day's walkthrough at `/prep/?date=YYYY-MM-DD`.

Without a date it opens today, or the next day with prep. Checking a step posts to
`prep_check`, which goes through `set_prep_check` (#54) so batch states follow.
"""

from __future__ import annotations

import datetime

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views import View
from django.views.generic import TemplateView

from accounts.scoping import Action, get_for_household_or_404, get_household
from planning.models import PrepKind, PrepTask
from planning.prep_page import build_page, day_label, next_prep_date
from planning.services.prep import set_prep_check
from rotation.services.weeks import household_today


def _parse_date(value):
    try:
        date = datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None
    if date and not datetime.MINYEAR < date.year < datetime.MAXYEAR:
        return None
    return date


def prep_url(date: datetime.date) -> str:
    return f"{reverse('planning:prep')}?{urlencode({'date': date.isoformat()})}"


def _task_date(task: PrepTask) -> datetime.date:
    """The day a task shows on: its batch's cook date, or the day before a thawed meal."""
    if task.kind == PrepKind.THAW:
        return task.meal.date - datetime.timedelta(days=1)
    return task.batch.cook_date


class PrepView(LoginRequiredMixin, TemplateView):
    template_name = "planning/prep/page.html"
    extra_context = {"nav_section": "planner"}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        household = get_household(self.request)
        date = _parse_date(self.request.GET.get("date"))
        if date is None:
            date = next_prep_date(household, household_today(household))
        page = build_page(household, date, household.units) if date else None
        context.update(
            page=page,
            # A finished day can show its steps again to fix a mistaken check (docs/prep.md).
            reviewing=bool(page and page.done and self.request.GET.get("review") == "1"),
            review_url=f"{prep_url(date)}&review=1" if date else "",
            date=date,
            date_label=day_label(date) if date else "",
            planner_url=reverse("planning:planner"),
        )
        return context


class PrepCheckView(LoginRequiredMixin, View):
    """Check or uncheck one step. htmx gets the new summary; a plain form post goes back to the
    page. When the last step is checked, the page reloads into its Done state."""

    http_method_names = ["post"]

    def post(self, request, pk):
        household = get_household(request, Action.CHECK)  # a Child may tick steps
        task = get_for_household_or_404(
            PrepTask.objects.select_related("batch", "meal"),
            household,
            via="batch__plan__household",
            pk=pk,
        )
        checked = request.POST.get("checked") in {"on", "1", "true"}
        set_prep_check(task, checked, request.user)
        date = _task_date(task)
        if not request.htmx:
            return redirect(prep_url(date))
        page = build_page(household, date, household.units)
        if page.done:
            response = HttpResponse(status=204)
            response["HX-Redirect"] = prep_url(date)
            return response
        return render(request, "planning/prep/summary.html", {"page": page})
