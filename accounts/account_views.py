"""Settings Plan section and Delete account (#70u).

Usage reads `usage_snapshot` (docs/ai.md#limits), the same snapshot the Callie panel reads. The
Callie budget shows as a meter in words, never dollars. A household on the free trial sees its
trial plan and messages instead. Both Settings views mark the meters `data-callie-refresh="usage"`,
so they refresh after each chat message.

Delete account asks for the password on the confirm step (docs/accounts.md#account-deletion).
allauth's ReauthenticateForm checks it and records the reauthentication, then `delete_account`
runs and the browser session ends.
"""

from dataclasses import dataclass
from decimal import Decimal

from allauth.account.forms import ReauthenticateForm
from allauth.account.internal.flows.reauthentication import reauthenticate_by_password
from allauth.core import ratelimit
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from ai.limits import Trial, usage_snapshot

from .deletion import delete_account
from .models import Household
from .scoping import Action, get_household

TOO_MANY_TRIES = "Too many tries. Wait a minute and try again."


@dataclass(frozen=True)
class Usage:
    plans_used: int
    plans_per_week: int
    callie_percent: int  # share of the weekly Callie budget used, 0 to 100
    trial: Trial | None = None  # None for a demo household

    @property
    def trial_meters(self) -> list[dict]:
        """The free trial's plan and messages as meters ("3 of 15 used")."""
        if self.trial is None:
            return []
        rows = [
            ("Free plan", self.trial.plans, self.trial.plans_left),
            ("Free messages", self.trial.turns, self.trial.turns_left),
        ]
        return [
            {
                "label": label,
                "value": f"{total - left} of {total} used",
                "percent": round(100 * (total - left) / total) if total else 100,
            }
            for label, total, left in rows
        ]

    @property
    def plans_percent(self) -> int:
        if self.plans_per_week <= 0:
            return 100
        return min(100, round(100 * self.plans_used / self.plans_per_week))

    @property
    def plans_label(self) -> str:
        return f"{min(self.plans_used, self.plans_per_week)} of {self.plans_per_week} used"

    @property
    def callie_label(self) -> str:
        return callie_words(self.callie_percent)


def callie_words(percent: int) -> str:
    """The Callie meter in words ("About a third used"), so Settings never shows dollars."""
    if percent <= 0:
        return "None used"
    if percent < 15:
        return "A little used"
    if percent < 42:
        return "About a third used"
    if percent < 60:
        return "About half used"
    if percent < 85:
        return "About two thirds used"
    if percent < 100:
        return "Almost all used"
    return "All used"


def plan_usage(household) -> Usage:
    """This week's plans and Callie budget for `household`, and its free trial if it's on one."""
    snapshot = usage_snapshot(household)
    return Usage(
        plans_used=snapshot.plans_used,
        plans_per_week=snapshot.plans_per_week,
        callie_percent=callie_percent(snapshot.budget, snapshot.budget_left),
        trial=snapshot.trial,
    )


def callie_percent(budget: Decimal, left: Decimal) -> int:
    """Share of the budget used, 0 to 100. 0 only when nothing is spent and 100 only when
    nothing is left (when chat stops), so rounding never says "None used" or "All used"
    while that isn't true."""
    if budget <= 0 or left <= 0:
        return 100
    if left >= budget:
        return 0
    return min(99, max(1, round(100 * (budget - left) / budget)))


def _page(request, template, context, status=200):
    context.setdefault("nav_section", "settings")
    return render(request, template, context, status=status)


@login_required
@require_http_methods(["GET"])
def settings_plan(request):
    household = get_household(request, Action.EDIT)
    return _page(
        request,
        "settings/plan.html",
        {
            "title": "Callie plan",
            "usage": plan_usage(household),
            "plans_per_week": settings.AI_PLANS_PER_WEEK,
        },
    )


def household_phrase(household) -> str:
    """'the Watsons household' for a household named 'The Watsons'."""
    name = household.name.strip()
    if name.lower().startswith("the "):
        name = name[4:].strip()
    if not name:
        return "your household"
    if name.lower().endswith("household"):
        return f"the {name}"
    return f"the {name} household"


@login_required
@require_http_methods(["GET", "POST"])
def settings_delete(request):
    """Shows what goes, then deletes the account once the password checks out. Any role may
    delete their own login; only the Owner's takes the household with it."""
    household = get_household(request, Action.VIEW)
    form = ReauthenticateForm(user=request.user, data=request.POST or None)
    status = 200
    if request.method == "POST":
        if not ratelimit.consume(request, action="reauthenticate", user=request.user):
            messages.error(request, TOO_MANY_TRIES)
            status = 429
        elif form.is_valid():
            reauthenticate_by_password(request)
            delete_account(request.user)
            logout(request)
            messages.success(request, "Your account is deleted.")
            return redirect("accounts:landing")
        else:
            status = 400
    return _page(
        request,
        "settings/delete.html",
        {
            "title": "Delete account",
            "heading": "Delete your account?",
            "form": form,
            "household_phrase": household_phrase(household),
            "is_owner": household.owner_id == request.user.pk,
            # A member's own household, kept while they're away, goes with their login.
            "saved_household": Household.objects.filter(owner=request.user)
            .exclude(pk=household.pk)
            .first(),
        },
        status,
    )
