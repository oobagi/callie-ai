"""Connected agents: MCP clients a household owner approved (docs/ai.md#mcp-server).

django-oauth-toolkit stores the clients, grants, and tokens. A ConnectedAgent ties one client
to one household, so Settings can list it and Revoke can end its access.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from oauth2_provider.models import (
    get_access_token_model,
    get_application_model,
    get_grant_model,
    get_refresh_token_model,
)

from .models import AgentScope, ConnectedAgent, Household
from .scoping import get_for_household_or_404

# A self-registered client nobody approved within this long is pruned (open registration).
UNUSED_CLIENT_TTL = timedelta(days=1)


def granted_scope(requested: str, write: bool) -> str:
    """The scope the owner approved: read, plus write only if they chose it and it was asked for."""
    if write and "write" in requested.split():
        return AgentScope.WRITE
    return AgentScope.READ


def connect_agent(user, application, scope: str) -> ConnectedAgent:
    """Record that `user` approved `application` with `scope`. Approving again un-revokes it."""
    household = Household.objects.get(owner=user)
    agent, _ = ConnectedAgent.objects.update_or_create(
        household=household,
        application=application,
        defaults={"name": application.name or "Agent", "scope": scope, "revoked_at": None},
    )
    return agent


def _revoke_tokens(user, applications) -> None:
    """Delete the user's grants and tokens for these clients, so they must sign in again."""
    get_grant_model().objects.filter(user=user, application__in=applications).delete()
    for refresh in get_refresh_token_model().objects.filter(
        user=user, application__in=applications, revoked__isnull=True
    ):
        refresh.revoke()  # also deletes its access token
    for access in get_access_token_model().objects.filter(user=user, application__in=applications):
        access.revoke()


def revoke_connected_agent(user, agent_id) -> ConnectedAgent:
    """End one connected agent's access. Another household's agent is a 404. Safe to repeat."""
    household = Household.objects.filter(owner=user).first() if user else None
    with transaction.atomic():
        agent = get_for_household_or_404(ConnectedAgent, household, pk=agent_id)
        _revoke_tokens(household.owner, [agent.application_id])
        if agent.revoked_at is None:
            agent.revoked_at = timezone.now()
            agent.save(update_fields=["revoked_at"])
    return agent


def revoke_all_connected_agents(user) -> int:
    """End every connected agent's access for `user`. Account deletion (#70) calls this first.

    Revokes every token the user holds, even for a client with no ConnectedAgent row. Returns
    how many agents were newly revoked.
    """
    with transaction.atomic():
        applications = set()
        for model in (get_access_token_model(), get_refresh_token_model(), get_grant_model()):
            applications.update(
                model.objects.filter(user=user).values_list("application_id", flat=True)
            )
        _revoke_tokens(user, applications)
        return ConnectedAgent.objects.filter(household__owner=user, revoked_at=None).update(
            revoked_at=timezone.now()
        )


def prune_unused_clients(now=None) -> int:
    """Delete self-registered clients older than a day that no one approved. Returns the count."""
    now = now or timezone.now()
    Application = get_application_model()
    # Approving always makes a ConnectedAgent, so a client with none never got a user's token.
    stale = Application.objects.filter(
        registration_source=Application.RegistrationSource.DCR,
        created__lt=now - UNUSED_CLIENT_TTL,
        connected_agents__isnull=True,
    )
    count = 0
    for application in stale:
        application.delete()
        count += 1
    return count
