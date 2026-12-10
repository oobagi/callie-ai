"""Run status and cancel for the signed-in household. A run is found through its household, so
another household's run is a 404."""

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts.scoping import get_household

from .models import GenerationRun
from .runs import cancel_run, get_run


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
