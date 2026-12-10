"""Accounts worker jobs. procrastinate finds this module on its own."""

import logging

from django.db import connection
from procrastinate.contrib.django import app

from .connected_agents import prune_unused_clients

logger = logging.getLogger(__name__)


@app.periodic(cron="17 4 * * *", periodic_id="prune_oauth_clients")
@app.task(name="accounts.prune_oauth_clients", queueing_lock="prune_oauth_clients")
def prune_oauth_clients(timestamp: int) -> None:
    """Delete self-registered OAuth clients that nobody approved within a day."""
    try:
        logger.info("Pruned %s unused OAuth clients", prune_unused_clients())
    finally:
        connection.close()
