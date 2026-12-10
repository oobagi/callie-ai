"""AI worker jobs. procrastinate finds this module on its own."""

from django.db import connection
from procrastinate.contrib.django import app

from .work import execute_run, fail_if_active


def household_lock(household_id: int) -> str:
    """procrastinate lock name: one AI job runs at a time per household."""
    return f"ai-household-{household_id}"


# No automatic retries: a model error should not spend more. A killed worker's job is requeued
# by `retry_stalled_jobs`, and `execute_run` is safe to rerun.
@app.task(name="ai.run", retry=False)
def run_ai_job(run_id: int) -> None:
    try:
        execute_run(run_id)
    except Exception:
        fail_if_active(run_id)
        raise
    finally:
        # Sync jobs run on a pool thread. Close its connection so a dead one never lingers.
        connection.close()
