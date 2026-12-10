"""Run status and cancel, and the Callie chat endpoints, for the signed-in household. A run or
turn is found through its household, so another household's is a 404."""

import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts.scoping import get_household
from planning.services.batches import PlanValidationError
from planning.services.edits import EditError

from .limits import LimitReached
from .models import GenerationRun
from .runs import cancel_run, get_run
from .turns import (
    TurnNotWaiting,
    confirm_turn,
    conversation_for,
    get_turn,
    recent_turns,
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
    return JsonResponse(_status(get_run(get_household(request), run_id)))


@login_required
@require_POST
def run_cancel(request: HttpRequest, run_id: int) -> JsonResponse:
    return JsonResponse(_status(cancel_run(get_run(get_household(request), run_id))))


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


def _refused(limit: LimitReached) -> JsonResponse:
    return JsonResponse({"limit": limit.limit, "error": limit.message}, status=429)


@login_required
@require_GET
def chat(request: HttpRequest) -> JsonResponse:
    conversation = conversation_for(get_household(request))
    return JsonResponse({"turns": [turn_status(turn) for turn in recent_turns(conversation)]})


@login_required
@require_POST
def turn_start(request: HttpRequest) -> JsonResponse:
    household = get_household(request)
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
    return JsonResponse(turn_status(get_turn(get_household(request), run_id)))


@login_required
@require_POST
def turn_confirm(request: HttpRequest, run_id: int) -> JsonResponse:
    """Confirm (`approve` true) or Cancel (`approve` false) the turn's waiting ask."""
    run = get_turn(get_household(request), run_id)
    approve = _payload(request).get("approve") in (True, "true", "yes", "1", 1)
    try:
        run = confirm_turn(run, approve)
    except TurnNotWaiting:
        return JsonResponse({"error": "Callie isn't waiting for an answer."}, status=409)
    except LimitReached as limit:
        return _refused(limit)
    return JsonResponse(turn_status(run))


@login_required
@require_POST
def turn_undo(request: HttpRequest, run_id: int) -> JsonResponse:
    """The reply's Undo: revert every plan change the turn made."""
    run = get_turn(get_household(request), run_id)
    try:
        undone = undo_turn(run, request.user)
    except EditError as error:
        return JsonResponse({"error": str(error)}, status=409)
    except PlanValidationError:
        message = "Undoing that would leave a plan with errors. Use Undo on the plan instead."
        return JsonResponse({"error": message}, status=409)
    return JsonResponse({**turn_status(run), "undone": undone})
