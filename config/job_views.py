"""Staff-only page that runs the smoke job and polls its status with htmx."""

from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from procrastinate.contrib.django.models import ProcrastinateEvent, ProcrastinateJob

from config.tasks import smoke

# Statuses where the job has stopped for good. Polling ends on these.
FINAL_STATUSES = {"succeeded", "failed", "cancelled", "aborted"}


@staff_member_required
def smoke_page(request: HttpRequest) -> HttpResponse:
    job_id = request.GET.get("job")
    context = {"job": _job_context(int(job_id))} if job_id and job_id.isdigit() else {}
    return render(request, "jobs/smoke.html", context)


@staff_member_required
@require_POST
def smoke_start(request: HttpRequest) -> HttpResponse:
    job_id = smoke.defer(seconds=2)
    context = {"job": _job_context(job_id)}
    if request.htmx:
        return render(request, "jobs/_smoke_status.html", context)
    return redirect(f"{reverse('jobs:smoke')}?job={job_id}")


@staff_member_required
def smoke_status(request: HttpRequest, job_id: int) -> HttpResponse:
    return render(request, "jobs/_smoke_status.html", {"job": _job_context(job_id)})


def _job_context(job_id: int) -> dict:
    job = get_object_or_404(ProcrastinateJob, pk=job_id, task_name="smoke")
    finished = (
        ProcrastinateEvent.objects.filter(job=job, type__in=FINAL_STATUSES)
        .order_by("-at")
        .values_list("at", flat=True)
        .first()
    )
    return {
        "id": job.id,
        "status": job.status,
        "done": job.status in FINAL_STATUSES,
        "finished_at": finished,
        "status_url": reverse("jobs:smoke_status", args=[job.id]),
    }
