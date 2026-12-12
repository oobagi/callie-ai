"""Background jobs that belong to the project, not one app. The worker loads this module.

Run the worker with `make worker` (or `python manage.py procrastinate worker`).
"""

import logging
import time

from procrastinate.contrib.django import app

logger = logging.getLogger(__name__)


@app.task(name="smoke")
def smoke(seconds: float = 1.0) -> None:
    """Sleep briefly so the staff page can show the job queued, running, then done."""
    time.sleep(seconds)
    logger.info("Smoke job finished after %ss", seconds)


@app.periodic(cron="*/10 * * * *", periodic_id="retry_stalled_jobs")
@app.task(name="retry_stalled_jobs", queueing_lock="retry_stalled_jobs")
async def retry_stalled_jobs(timestamp: int) -> None:
    """Requeue jobs left in "doing" by a worker that died without shutting down.

    A worker that stops normally (Ctrl-C, SIGTERM) finishes its running jobs first. A killed
    worker stops sending heartbeats; after 30 seconds its jobs count as stalled.
    """
    for job in await app.job_manager.get_stalled_jobs():
        logger.warning("Retrying stalled job %s (%s)", job.id, job.task_name)
        await app.job_manager.retry_job(job)
