"""Settings: Use your own agent and Connected agents (#67, docs/ai.md#mcp-server).

Lists the household's connected MCP clients and revokes one. Revoking deletes that client's
grants and tokens for this user (`revoke_connected_agent`), so its next `/mcp` call gets 401.
"""

from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from .connected_agents import revoke_connected_agent
from .models import AgentScope, ConnectedAgent
from .scoping import Action, get_household


def _zone(household):
    try:
        return ZoneInfo(household.timezone or "UTC")
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo("UTC")


def _when(moment, zone, today) -> str:
    day = moment.astimezone(zone).date()
    if day == today:
        return "today"
    if day == today - timedelta(days=1):
        return "yesterday"
    if day.year == today.year:
        return f"{day:%b} {day.day}"
    return f"{day:%b} {day.day}, {day.year}"


def connected_agents(household):
    """The household's agents that still have access, newest first, each with a status line
    like "Read and write · Used today" (or "Connected Nov 10" before its first call)."""
    zone = _zone(household)
    today = timezone.now().astimezone(zone).date()
    agents = list(ConnectedAgent.objects.filter(household=household, revoked_at=None))
    for agent in agents:
        if agent.last_used_at:
            used = f"Used {_when(agent.last_used_at, zone, today)}"
        else:
            used = f"Connected {_when(agent.created_at, zone, today)}"
        agent.status = f"{AgentScope(agent.scope).label} · {used}"
    return agents


@login_required
@require_GET
def settings_agents(request):
    """How to connect Claude or ChatGPT, what each scope can do, and the connected agents.
    Owner only: Adults and Children can't connect or revoke agents."""
    household = get_household(request, Action.MANAGE)
    return render(
        request,
        "settings/agents.html",
        {
            "nav_section": "settings",
            "title": "Use your own agent",
            "mcp_url": settings.MCP_RESOURCE_URL,
            "agents": connected_agents(household),
        },
    )


@login_required
@require_POST
def settings_agent_revoke(request, agent_id):
    """End one agent's access. Another household's agent is a 404. Returns to `next`."""
    get_household(request, Action.MANAGE)
    agent = revoke_connected_agent(request.user, agent_id)
    messages.success(request, f"{agent.name} revoked")
    back = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        back, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        back = reverse("accounts:settings_agents")
    return redirect(back)
