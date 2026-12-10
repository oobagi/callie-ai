import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.urls import reverse
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob

from config.tasks import retry_stalled_jobs, smoke


def run_worker():
    """Run a worker in this process until the queue is empty, like a fresh worker start."""
    with app.replace_connector(app.connector.get_worker_connector()):
        app.run_worker(wait=False, install_signal_handlers=False, listen_notify=False)


@pytest.fixture(autouse=True)
def empty_queue(request):
    """Transactional tests don't flush procrastinate's unmanaged tables, so clear them."""
    yield
    if request.node.get_closest_marker("django_db"):
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


@pytest.fixture
def staff_client(client):
    user = get_user_model().objects.create_user(
        username="staff", email="staff@example.com", password="x", is_staff=True
    )
    client.force_login(user)
    return client


def test_retry_stalled_jobs_is_periodic():
    tasks = app.periodic_registry.periodic_tasks.values()
    periodic = next(t for t in tasks if t.task.name == "retry_stalled_jobs")
    assert periodic.cron == "*/10 * * * *"


@pytest.mark.django_db(transaction=True)
def test_queued_job_waits_in_postgres_until_a_worker_runs_it():
    job_id = smoke.defer(seconds=0)
    # No worker is running: the job sits in PostgreSQL, so a worker restart doesn't lose it.
    assert ProcrastinateJob.objects.get(pk=job_id).status == "todo"

    run_worker()

    assert ProcrastinateJob.objects.get(pk=job_id).status == "succeeded"


@pytest.mark.django_db(transaction=True)
def test_job_of_a_killed_worker_runs_again():
    job_id = smoke.defer(seconds=0)
    # A worker took the job, then died: no heartbeat for a minute.
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO procrastinate_workers (last_heartbeat)"
            " VALUES (now() - interval '1 minute') RETURNING id"
        )
        (worker_id,) = cursor.fetchone()
        cursor.execute(
            "UPDATE procrastinate_jobs SET status = 'doing', worker_id = %s WHERE id = %s",
            [worker_id, job_id],
        )
    retry_stalled_jobs.defer(timestamp=0)

    # The first run resets the stalled job; a worker can finish before it sees the reset job,
    # so a second start (like the next worker boot) runs it.
    run_worker()
    run_worker()

    assert ProcrastinateJob.objects.get(pk=job_id).status == "succeeded"


@pytest.mark.django_db
def test_page_is_staff_only(client):
    user = get_user_model().objects.create_user(
        username="cook", email="cook@example.com", password="x"
    )
    client.force_login(user)
    response = client.get(reverse("jobs:smoke"))
    assert response.status_code == 302
    assert "/admin/login/" in response["Location"]
    response = client.post(reverse("jobs:smoke_start"))
    assert response.status_code == 302
    assert not ProcrastinateJob.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_page_polls_until_the_job_ends(staff_client):
    assert staff_client.get(reverse("jobs:smoke")).status_code == 200

    response = staff_client.post(reverse("jobs:smoke_start"), headers={"HX-Request": "true"})
    job = ProcrastinateJob.objects.get(task_name="smoke")
    status_url = reverse("jobs:smoke_status", args=[job.id])
    html = response.content.decode()
    assert f'hx-get="{status_url}"' in html
    assert 'hx-trigger="every 1s"' in html
    assert "waiting for the worker" in html

    run_worker()

    html = staff_client.get(status_url).content.decode()
    assert f"Job {job.id} succeeded" in html
    assert "hx-trigger" not in html


@pytest.mark.django_db
def test_start_without_htmx_redirects_to_the_page(staff_client):
    response = staff_client.post(reverse("jobs:smoke_start"))
    job = ProcrastinateJob.objects.get(task_name="smoke")
    assert response["Location"] == f"{reverse('jobs:smoke')}?job={job.id}"
    html = staff_client.get(response["Location"]).content.decode()
    assert 'hx-trigger="every 1s"' in html


@pytest.mark.django_db
def test_status_of_unknown_job_is_404(staff_client):
    assert staff_client.get(reverse("jobs:smoke_status", args=[999999])).status_code == 404
