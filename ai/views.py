"""Run status and cancel, and the Callie chat endpoints, for the signed-in household. A run or
turn is found through its household, so another household's is a 404.

The JSON chat endpoints are the turn API (#64). The `chat_*` views render the same turns as HTML
for the Callie panel (#66): the thread, a sent message, one turn while the panel polls it, and a
Confirm or Cancel answer.

Deleting the account confirms with the user's password (docs/accounts.md#account-deletion). The
confirm views check it with allauth's ReauthenticateForm, record the reauthentication, and only
then pass the yes on; the password never reaches the turn or the model."""

import datetime
import json
from functools import wraps

from allauth.account.forms import ReauthenticateForm
from allauth.account.internal.flows.reauthentication import reauthenticate_by_password
from allauth.core import ratelimit
from django import forms
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST
from django_htmx.http import HttpResponseClientRedirect

from accounts.scoping import Action, get_household
from planning.services.batches import PlanValidationError
from planning.services.edits import EditError
from planning.views_run_status import chat_status, turn_plan_run

from .limits import (
    ONE_JOB,
    TRIAL_PLANS,
    TRIAL_TURNS,
    WEEKLY_BUDGET,
    WEEKLY_PLANS,
    LimitReached,
    usage_snapshot,
    week_start,
    weekly_budget_limit,
)
from .models import GenerationRun, RunState
from .runs import cancel_run, get_run
from .turns import (
    PasswordNeeded,
    TurnNotWaiting,
    confirm_turn,
    conversation_for,
    get_turn,
    needs_password,
    recent_turns,
    settings_url,
    start_turn,
    turn_status,
    undo_turn,
)


def _status(run: GenerationRun) -> dict:
    return {
        "id": run.pk,
        "kind": run.kind,
        "state": run.state,
        "label": run.get_state_display(),
        "done": run.is_final,
        "error": run.error,
    }


@login_required
@require_GET
def run_status(request: HttpRequest, run_id: int) -> JsonResponse:
    return JsonResponse(_status(get_run(get_household(request, Action.EDIT), run_id)))


@login_required
@require_POST
def run_cancel(request: HttpRequest, run_id: int) -> JsonResponse:
    return JsonResponse(_status(cancel_run(get_run(get_household(request, Action.EDIT), run_id))))


# Chat


def _payload(request: HttpRequest) -> dict:
    """A JSON body, or form fields with `context` as a JSON string."""
    if request.content_type == "application/json":
        try:
            data = json.loads(request.body or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}
    data = request.POST.dict()
    try:
        data["context"] = json.loads(data.get("context") or "{}")
    except ValueError:
        data["context"] = {}
    return data


ENTER_PASSWORD = "Enter your password to confirm."
# Until the chat card has a password field (#66b), the panel points to the Settings page.
USE_SETTINGS = "This needs your password. Do it in Settings instead:"
WRONG_PASSWORD = "That isn't your password."
TOO_MANY_TRIES = "Too many tries. Wait a minute and try again."


def _password_problem(request: HttpRequest, run: GenerationRun, approve: bool, password) -> str:
    """Why a yes can't go on yet, or "" when no password is needed or it checks out. A good
    password is recorded as a reauthentication, as on the Delete account page."""
    if not approve or not needs_password(run):
        return ""
    if not password:
        return ENTER_PASSWORD
    if not ratelimit.consume(request, action="reauthenticate", user=request.user):
        return TOO_MANY_TRIES
    form = ReauthenticateForm(user=request.user, data={"password": str(password)})
    if not form.is_valid():
        return WRONG_PASSWORD
    reauthenticate_by_password(request)
    return ""


def _refused(limit: LimitReached) -> JsonResponse:
    return JsonResponse({"limit": limit.limit, "error": limit.message}, status=429)


@login_required
@require_GET
def chat(request: HttpRequest) -> JsonResponse:
    conversation = conversation_for(get_household(request, Action.EDIT))
    return JsonResponse({"turns": [turn_status(turn) for turn in recent_turns(conversation)]})


@login_required
@require_POST
def turn_start(request: HttpRequest) -> JsonResponse:
    household = get_household(request, Action.EDIT)
    data = _payload(request)
    try:
        run = start_turn(
            conversation_for(household), data.get("text"), data.get("context"), actor=request.user
        )
    except LimitReached as limit:
        return _refused(limit)
    except ValidationError as error:
        return JsonResponse({"error": error.messages[0]}, status=400)
    return JsonResponse(turn_status(run), status=201)


@login_required
@require_GET
def turn_detail(request: HttpRequest, run_id: int) -> JsonResponse:
    return JsonResponse(turn_status(get_turn(get_household(request, Action.EDIT), run_id)))


@login_required
@require_POST
def turn_confirm(request: HttpRequest, run_id: int) -> JsonResponse:
    """Confirm (`approve` true) or Cancel (`approve` false) the turn's waiting ask."""
    run = get_turn(get_household(request, Action.EDIT), run_id)
    data = _payload(request)
    approve = data.get("approve") in (True, "true", "yes", "1", 1)
    if problem := _password_problem(request, run, approve, data.get("password")):
        return JsonResponse({"error": problem}, status=429 if problem == TOO_MANY_TRIES else 400)
    try:
        run = confirm_turn(run, approve, reauthenticated=needs_password(run))
    except TurnNotWaiting:
        return JsonResponse({"error": "Callie isn't waiting for an answer."}, status=409)
    except PasswordNeeded:
        return JsonResponse({"error": ENTER_PASSWORD}, status=400)
    except LimitReached as limit:
        return _refused(limit)
    return JsonResponse(turn_status(run))


@login_required
@require_POST
def turn_undo(request: HttpRequest, run_id: int) -> JsonResponse:
    """The reply's Undo: revert every plan change the turn made."""
    run = get_turn(get_household(request, Action.EDIT), run_id)
    try:
        undone = undo_turn(run, request.user)
    except EditError as error:
        return JsonResponse({"error": str(error)}, status=409)
    except PlanValidationError:
        message = "Undoing that would leave a plan with errors. Use Undo on the plan instead."
        return JsonResponse({"error": message}, status=409)
    return JsonResponse({**turn_status(run), "undone": undone})


# Chat as HTML, for the Callie panel


# What an Undo on the What changed card refreshes on the page behind (plan changes only).
UNDO_CHANGED = ["calendar", "plan", "shopping"]
# The usage meters (Settings) refresh after a send and when a turn ends, so they count the
# message, its cost, or a message given back.
USAGE = "usage"


def _tell_page(response: HttpResponse, changed: list[str]) -> HttpResponse:
    """Name the parts of the page behind that should refresh (docs/ai.md#the-agent)."""
    response["HX-Trigger"] = json.dumps({"callie:changed": {"changed": changed}})
    return response


def _limit_view(household, limit: str) -> dict:
    """A limit message for the chat: which limit, and when it frees up (docs/ai.md#limits)."""
    monday = week_start(household) + datetime.timedelta(days=7)
    day = f"Monday, {monday:%b} {monday.day}"
    if limit == WEEKLY_PLANS:
        return {
            "title": f"You've used this week's {settings.AI_PLANS_PER_WEEK} plans",
            "body": f"Plans free up {day}. Chat and edits still work.",
        }
    if limit == WEEKLY_BUDGET:
        return {
            "title": "You've used this week's Callie budget",
            "body": f"Callie frees up {day}. You can still edit plans yourself.",
        }
    if limit == TRIAL_TURNS:
        return {
            "title": "You've used your free messages",
            "body": "You can still plan by hand: edit plans, recipes, and shopping yourself.",
        }
    if limit == TRIAL_PLANS:
        return {
            "title": "You've used your free plan",
            "body": "You can still plan by hand: place a saved plan or add meals yourself.",
        }
    if limit == ONE_JOB:
        return {
            "title": "Callie is already working on a request",
            "body": "It frees up when that one finishes. Try again then.",
        }
    return {"title": "Callie can't take that right now", "body": "Try again later."}


class ConfirmPasswordForm(forms.Form):
    """The password field on a confirm card for an ask that needs it (deleting the account,
    changing the login email). It posts to `chat_answer`, which checks it; it never reaches the
    turn or the model."""

    password = forms.CharField(label="Your password", widget=forms.PasswordInput)


def _turn_view(run) -> dict:
    """One turn for the chat templates: `turn_status`, when Callie answered, the context to
    send again on Retry, and the limit that stopped it, if one did."""
    turn = {**turn_status(run), "time": run.finished_at or run.created_at}
    turn["context_json"] = json.dumps(turn["context"] or {})
    turn["limit"] = None
    turn["password_form"] = None
    turn["deletes_account"] = False
    if turn["confirmation"] and turn["confirmation"]["password"]:
        calls = (run.pending_confirmation or {}).get("calls", [])
        turn["password_form"] = ConfirmPasswordForm(auto_id=f"callie-turn-{run.pk}-%s")
        turn["deletes_account"] = any(call.get("tool") == "delete_account" for call in calls)
    if run.state == RunState.FAILED and run.error == weekly_budget_limit().message:
        turn["limit"] = _limit_view(run.household, WEEKLY_BUDGET)
    # A plan the turn started shows under its steps, the same run the shell shows (#223).
    turn["plan_run"] = turn_plan_run(run)
    turn["plan_status"] = chat_status(turn["plan_run"]) if turn["plan_run"] else None
    return turn


def _chat_login_required(view):
    """`login_required` for the panel. A signed-out htmx request (a session that expired
    mid-turn) sends the whole page to the login page, back to the page the user was on, instead
    of swapping the login form into the thread."""

    @wraps(view)
    def wrapped(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if request.user.is_authenticated:
            return view(request, *args, **kwargs)
        if request.htmx:
            page = request.htmx.current_url_abs_path or "/"
            return HttpResponseClientRedirect(redirect_to_login(page).url)
        return redirect_to_login(request.get_full_path())

    return wrapped


def _turn_response(
    request: HttpRequest,
    run,
    *,
    sent: bool = False,
    notice: str = "",
    notice_url: str = "",
    limit: dict | None = None,
    undone: bool = False,
) -> HttpResponse:
    turn = _turn_view(run)
    context = {
        "turn": turn,
        "tz": run.household.timezone,
        "sent": sent,
        "notice": notice,
        "notice_url": notice_url,
        "limit": limit,
    }
    response = render(request, "ai/chat/_turn.html", context)
    if undone:
        return _tell_page(response, UNDO_CHANGED)
    if sent or turn["done"]:
        # Pages refresh the parts a turn changed (docs/ai.md#the-agent, "Live page updates"),
        # and the usage meters and the trial line count the message.
        _with_trial(response, run.household)
        return _tell_page(response, [*turn["changed"], USAGE] if turn["done"] else [USAGE])
    return response


def _notice(
    request: HttpRequest, message: str, text: str = "", limit: dict | None = None
) -> HttpResponse:
    """Why a message didn't start (a limit or bad input), under what the user typed."""
    context = {"message": message, "text": text, "limit": limit}
    return render(request, "ai/chat/_notice.html", context)


@_chat_login_required
@require_GET
def chat_thread(request: HttpRequest) -> HttpResponse:
    household = get_household(request, Action.EDIT)
    turns = [_turn_view(run) for run in recent_turns(conversation_for(household))]
    context = {"turns": turns, "tz": household.timezone, "trial": usage_snapshot(household).trial}
    return render(request, "ai/chat/_thread.html", context)


def _with_trial(response: HttpResponse, household) -> HttpResponse:
    """Add the thread's free-trial line, swapped in place, so it counts the message just sent
    or given back. It reads the snapshot Settings reads."""
    trial = usage_snapshot(household).trial
    if trial is not None:
        line = render_to_string("ai/chat/_trial.html", {"trial": trial, "oob": True})
        response.content += line.encode()
    return response


@_chat_login_required
@require_POST
def chat_send(request: HttpRequest) -> HttpResponse:
    household = get_household(request, Action.EDIT)
    data = _payload(request)
    text = str(data.get("text") or "").strip()
    try:
        run = start_turn(conversation_for(household), text, data.get("context"), actor=request.user)
    except LimitReached as limit:
        notice = _notice(request, limit.message, text, _limit_view(household, limit.limit))
        return _with_trial(notice, household)
    except ValidationError as error:
        return _notice(request, error.messages[0], text[:200])
    return _turn_response(request, run, sent=True)


@_chat_login_required
@require_GET
def chat_turn(request: HttpRequest, run_id: int) -> HttpResponse:
    return _turn_response(request, get_turn(get_household(request, Action.EDIT), run_id))


@_chat_login_required
@require_POST
def chat_answer(request: HttpRequest, run_id: int) -> HttpResponse:
    """Confirm or Cancel from the confirm card; the turn re-renders and polls again."""
    run = get_turn(get_household(request, Action.EDIT), run_id)
    approve = request.POST.get("approve") == "yes"
    password = request.POST.get("password")
    if approve and password is None and needs_password(run):
        return _turn_response(request, run, notice=USE_SETTINGS, notice_url=settings_url(run))
    if problem := _password_problem(request, run, approve, password):
        return _turn_response(request, run, notice=problem)
    try:
        run = confirm_turn(run, approve, reauthenticated=needs_password(run))
    except TurnNotWaiting:
        run.refresh_from_db()
    except PasswordNeeded:
        return _turn_response(request, run, notice=ENTER_PASSWORD)
    except LimitReached as limit:
        # Still waiting: keep the turn and its card, say which limit, and let them Confirm again.
        return _turn_response(request, run, limit=_limit_view(run.household, limit.limit))
    return _turn_response(request, run)


@_chat_login_required
@require_POST
def chat_undo(request: HttpRequest, run_id: int) -> HttpResponse:
    """The What changed card's Undo: revert the turn's plan changes, then re-render the turn.
    The page behind refreshes the plan parts it shows."""
    run = get_turn(get_household(request, Action.EDIT), run_id)
    try:
        undo_turn(run, request.user)
    except EditError as error:
        return _turn_response(request, run, notice=str(error))
    except PlanValidationError:
        notice = "Undoing that would leave a plan with errors. Use Undo on the plan instead."
        return _turn_response(request, run, notice=notice)
    return _turn_response(request, run, undone=True)
