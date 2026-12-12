"""Rotation worker jobs. procrastinate finds this module on its own."""

import logging

from django.db import connection
from procrastinate.contrib.django import app

from rotation.services.placement import place_rotation_weeks

logger = logging.getLogger(__name__)


# Hourly, so each household's date is checked within an hour of its own midnight (cron runs in
# UTC). Repeats are no-ops: a week with a run is never placed again. `queueing_lock` keeps one
# queued and `lock` one running; a missed hour is caught up by the next.
@app.periodic(cron="7 * * * *", periodic_id="place_rotation_weeks")
@app.task(
    name="rotation.place_weeks",
    queueing_lock="place_rotation_weeks",
    lock="place_rotation_weeks",
    retry=False,
)
def place_rotation_weeks_job(timestamp: int) -> None:
    """Place due rotation weeks (docs/schedules.md#execution-rules)."""
    try:
        runs = place_rotation_weeks()
        logger.info("Rotation placement made %s runs", len(runs))
    finally:
        # Sync jobs run on a pool thread. Close its connection so a dead one never lingers.
        connection.close()
