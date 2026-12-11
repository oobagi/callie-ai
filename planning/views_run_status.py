"""The household's plan run, shown on every page until it is dealt with (#223).

A new plan or a rotation week's draft runs in the background. While it runs, and once it has a
draft to review or has failed, the shell shows one compact status that links back to the run.
The Planner, and the page the draft is headed for (Saved plans for a new plan, Rotation for a
rotation week), show it inline instead.

Only roles that make AI plans (Owner, Adult) see it; runs are found through the household, so
another household's run never shows. Nothing here places meals or changes a run: Retry posts to
the run's own retry view, and Dismiss only hides a finished run for this login's session.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.scoping import Action, can, current_household, current_role, get_household
from ai.models import ACTIVE_STATES, PLAN_KINDS, RunKind, RunState
from ai.runs import get_run
from ai.work import WENT_WRONG

DISMISSED_KEY = "dismissed_runs"
DISMISSED_KEPT = 20
# A failed or cancelled run shows for this long after it ends, unless dismissed.
ENDED_SHOWS_FOR = datetime.timedelta(days=1)
# How far back to look for a draft waiting or a recent failure.
LOOKBACK = 10

PLANNER, SAVED, ROTATION = "planner", "saved", "rotation"
SURFACES = (PLANNER, SAVED, ROTATION)

WORKING, STOPPING, READY, FAILED, CANCELLED = "working", "stopping", "ready", "failed", "cancelled"


@dataclass
class RunStatus:
    """What the shell and the inline banner print for one run.

    `title` is the banner's bold line and `body` its sentence; `short` is the pill's one line.
    `url` opens the run (its progress or review page, or Rotation); `action` names that link.
    `retry_url` posts a new try; it is empty when this run can't be retried from here.
    """

    run: object
    phase: str
    title: str
    body: str
    url: str
    action: str
    retry_url: str = ""
    week: datetime.date | None = None

    @property
    def short(self):
        if self.phase == WORKING:
            return self.title
        if self.phase == STOPPING:
            return "Stopping..."
        draft = "Draft" if self.is_rotation else "Plan"
        endings = {READY: f"{draft} ready", FAILED: f"{draft} failed"}
        return endings.get(self.phase, "Plan cancelled")

    @property
    def is_active(self):
        return self.phase in (WORKING, STOPPING)

    @property
    def is_ready(self):
        return self.phase == READY

    @property
    def has_ended(self):
        return self.phase in (FAILED, CANCELLED)

    @property
    def is_rotation(self):
        return self.run.kind == RunKind.ROTATION

    @property
    def surfaces(self):
        """The pages that show this run inline (and so hide the shell's pill)."""
        return (PLANNER, ROTATION) if self.is_rotation else (PLANNER, SAVED)


def _week_label(start):
    from planning.views_generate import _range_label

    return _range_label(start, 7)


def _rotation_run(run):
    try:
        return run.rotation_run
    except ObjectDoesNotExist:
        return None


def _new_plan_status(run) -> RunStatus | None:
    url = reverse("planning:generate_run", args=[run.pk])
    if run.state in ACTIVE_STATES and run.cancel_requested:
        return RunStatus(run, STOPPING, "Stopping your plan...", "Nothing will be saved.", url, "")
    if run.state in ACTIVE_STATES:
        return RunStatus(
            run,
            WORKING,
            "Making your plan...",
            "Usually under a minute.",
            url,
            "View progress",
        )
    if run.state == RunState.READY and run.draft_id:
        return RunStatus(
            run,
            READY,
            "Your new plan is ready",
            "Review it, then save or place it.",
            url,
            "Review plan",
        )
    retry = reverse("planning:generate_retry", args=[run.pk])
    unchanged = "Nothing was saved. Your plans are unchanged."
    if run.state == RunState.FAILED:
        if run.error == WENT_WRONG:
            title = "Callie is unavailable right now"
        else:
            title = "Callie couldn't finish your plan"
        return RunStatus(run, FAILED, title, unchanged, url, "", retry)
    if run.state == RunState.CANCELLED:
        return RunStatus(run, CANCELLED, "Plan cancelled", unchanged, url, "", retry)
    return None


def _rotation_status(run, today) -> RunStatus | None:
    from rotation.models import RunResult
    from rotation.services.callie import can_retry

    week_run = _rotation_run(run)
    if week_run is None:
        return None
    week = _week_label(week_run.week_start)
    rotation_url = reverse("rotation:rotation")
    if run.state in ACTIVE_STATES and not run.cancel_requested:
        return RunStatus(
            run,
            WORKING,
            f"Drafting {week}...",
            "It waits on Rotation for you to approve.",
            rotation_url,
            "Open Rotation",
            week=week_run.week_start,
        )
    if run.state == RunState.READY and week_run.result == RunResult.DRAFT_WAITING:
        return RunStatus(
            run,
            READY,
            f"Your plan for {week} is ready",
            "Review it, then approve it for your calendar.",
            reverse("rotation:review", args=[week_run.pk]),
            "Review plan",
            week=week_run.week_start,
        )
    if run.state == RunState.FAILED:
        retry = ""
        if can_retry(week_run, today):
            retry = reverse("rotation:retry", args=[week_run.week_start.isoformat()])
        return RunStatus(
            run,
            FAILED,
            f"Callie couldn't draft {week}",
            "Nothing was placed. Your calendar is unchanged.",
            rotation_url,
            "" if retry else "Open Rotation",
            retry,
            week=week_run.week_start,
        )
    return None


def _status(run, today) -> RunStatus | None:
    if run.kind == RunKind.ROTATION:
        return _rotation_status(run, today)
    return _new_plan_status(run)


def _dismissed(request) -> set[int]:
    return {int(pk) for pk in request.session.get(DISMISSED_KEY) or [] if str(pk).isdigit()}


def run_status_for(request) -> RunStatus | None:
    """The household's plan run to show, or None. Cached on the request.

    First a run in flight; otherwise the newest of a draft waiting for review and a run that
    failed (or was cancelled) in the last day and wasn't dismissed.
    """
    if hasattr(request, "_run_status"):
        return request._run_status
    request._run_status = None
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    household = current_household(request)
    if household is None or not can(current_role(request), Action.EDIT):
        return None

    from rotation.services.weeks import household_today

    runs = household.ai_runs.filter(kind__in=PLAN_KINDS).select_related("rotation_run")
    today = household_today(household)
    for run in runs.filter(state__in=ACTIVE_STATES)[:LOOKBACK]:
        status = _status(run, today)
        if status is not None:
            request._run_status = status
            return status

    dismissed = _dismissed(request)
    since = timezone.now() - ENDED_SHOWS_FOR
    ended = [RunState.READY, RunState.FAILED, RunState.CANCELLED]
    for run in runs.filter(state__in=ended)[:LOOKBACK]:
        if run.state != RunState.READY:
            if run.pk in dismissed or (run.finished_at or run.created_at) < since:
                continue
        status = _status(run, today)
        if status is not None:
            request._run_status = status
            return status
    return None


# Chat (#223): a turn that started a plan shows that run inline, under its steps.
CHAT_TOOL = "generate_plan"


def chat_status(run) -> RunStatus | None:
    """A chat-started plan run as its turn shows it. Unlike the shell, a finished run stays in
    the thread as it ended (no Dismiss, no time limit), so a reload shows the same run."""
    status = _new_plan_status(run)
    if status is not None and status.phase == WORKING:
        status.title = "Generating plan..."
    return status


def turn_plan_run(turn):
    """The plan run a chat turn started with `generate_plan`, from its tool log, or None."""
    ids = [
        call["result"]["run_id"]
        for call in turn.tool_calls
        if call.get("tool") == CHAT_TOOL
        and isinstance(call.get("result"), dict)
        and isinstance(call["result"].get("run_id"), int)
    ]
    if not ids:
        return None
    return turn.household.ai_runs.filter(pk=ids[-1], kind=RunKind.NEW_PLAN).first()


@dataclass
class ChatCard:
    run: object
    status: RunStatus | None
    changed: bool


def _chat_cards(request) -> list[ChatCard]:
    """The chat's plan cards on the page (`chat_run=<id>:<phase>`, sent by the pill's
    hx-include), each with its run's status now."""
    household = current_household(request)
    if household is None or not can(current_role(request), Action.EDIT):
        return []
    cards = []
    for value in request.GET.getlist("chat_run")[:LOOKBACK]:
        pk, _, phase = value.partition(":")
        run = None
        if pk.isdigit():
            run = household.ai_runs.filter(pk=int(pk), kind=RunKind.NEW_PLAN).first()
        if run is None:
            continue
        status = chat_status(run)
        cards.append(ChatCard(run, status, phase != (status.phase if status else "")))
    return cards


def _surface(request):
    surface = request.GET.get("surface") or request.POST.get("surface") or ""
    return surface if surface in SURFACES else ""


def _page_url(request):
    """The page the pill sits on: htmx sends it with each poll and Dismiss."""
    current = request.htmx.current_url if request.htmx else ""
    if current and url_has_allowed_host_and_scheme(
        current, {request.get_host()}, request.is_secure()
    ):
        parts = urlsplit(current)
        return parts.path, parts.path + (f"?{parts.query}" if parts.query else "")
    return reverse("planning:planner"), reverse("planning:planner")


def _render(request, status, chat_cards=()):
    """The shell pill (the page's one poller) and, out of band, the inline banner on a page
    that shows the run inline and any chat card whose run changed."""
    page_path, page_url = _page_url(request)
    context = {
        "run_status": status,
        "surface": _surface(request),
        "page_path": page_path,
        "page_url": page_url,
        "chat_cards": [card for card in chat_cards if card.changed],
    }
    return render(request, "generate/_run_status.html", context)


@login_required
def run_current(request):
    """Polled by the shell while a run is in flight, and asked once when a chat turn changes
    something (it may have started a plan). Once nothing is in flight, the returned pill has no
    timer, so polling stops."""
    get_household(request, Action.VIEW)
    status = run_status_for(request)
    shown = (request.GET.get("run") or "", request.GET.get("phase") or "")
    now = (str(status.run.pk), status.phase) if status else ("", "")
    cards = _chat_cards(request)
    if shown == now and not any(card.changed for card in cards):
        return HttpResponse(status=204)  # htmx swaps nothing; the pill keeps its timer
    return _render(request, status, cards)


@login_required
@require_POST
def run_dismiss(request, run_id):
    """Hide a failed or cancelled run's status for this session. Changes no run."""
    household = get_household(request, Action.EDIT)
    run = get_run(household, run_id)
    if run.state in (RunState.FAILED, RunState.CANCELLED):
        kept = [pk for pk in request.session.get(DISMISSED_KEY) or [] if pk != run.pk]
        request.session[DISMISSED_KEY] = (kept + [run.pk])[-DISMISSED_KEPT:]
    if request.htmx:
        return _render(request, run_status_for(request))
    target = request.POST.get("next") or ""
    allowed = {request.get_host()}
    if target and url_has_allowed_host_and_scheme(target, allowed, request.is_secure()):
        return redirect(target)
    return redirect("planning:planner")
