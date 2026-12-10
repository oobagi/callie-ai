"""`/mcp`: token checks, the shared tool set, scopes, hints, History, and the rate limit (#65b)."""

import json
import logging
import secrets
from datetime import timedelta
from unittest import mock

import pytest
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import DatabaseError
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from accounts.connected_agents import connect_agent, revoke_connected_agent
from accounts.models import ConnectedAgent
from ai import tools as ai_tools
from ai.mcp import server as mcp_server
from ai.tools import HEAVY_WORK, CallieDeps, Step, ask, asks_first, reads
from planning.models import ChangeSource, PlanChange
from planning.services.edits import ChangeServings, apply_edit, snapshot, undo
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db

RESOURCE = "http://localhost:8000/mcp"
VERSION = "2025-11-25"


@pytest.fixture(autouse=True)
def site(settings):
    settings.MCP_RESOURCE_URL = RESOURCE
    settings.SITE_URL = "http://localhost:8000"
    cache.clear()  # rate-limit counters
    yield
    cache.clear()


@pytest.fixture
def sp():
    return sample_plan()


def give_token(user, *, name="Desk agent", scope="read write", resource=(RESOURCE,), raw=None):
    app = Application.objects.create(
        name=name,
        client_type="public",
        authorization_grant_type="authorization-code",
        redirect_uris="http://127.0.0.1/cb",
        registration_source="dcr",
    )
    connect_agent(user, app, scope)
    raw = raw or secrets.token_urlsafe(32)
    AccessToken.objects.create(
        user=user,
        application=app,
        token=raw,
        scope=scope,
        resource=list(resource),
        expires=timezone.now() + timedelta(hours=1),
    )
    return raw


def rpc(client, token, method, params=None, *, id=1):
    headers = {
        "HTTP_ACCEPT": "application/json, text/event-stream",
        "HTTP_MCP_PROTOCOL_VERSION": VERSION,
    }
    if token:
        headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}
    return client.post("/mcp", json.dumps(body), content_type="application/json", **headers)


def tool_list(client, token):
    response = rpc(client, token, "tools/list")
    assert response.status_code == 200, response.content
    return {tool["name"]: tool for tool in response.json()["result"]["tools"]}


def call(client, token, name, arguments=None):
    response = rpc(client, token, "tools/call", {"name": name, "arguments": arguments or {}})
    assert response.status_code == 200, response.content
    return response.json()["result"]


@pytest.fixture
def fake_tools(monkeypatch, sp):
    """A tool set shaped like #31's: a read, a plan edit, an asks-first step, and heavy work."""
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()

    @reads(toolset)
    async def read_plan(ctx: RunContext[CallieDeps]) -> Step:
        """Read the plan."""
        return Step(summary="Read the plan", data={"household": ctx.deps.household.name})

    @toolset.tool
    async def change_servings(ctx: RunContext[CallieDeps], servings: int) -> Step:
        """Change the rice bowl's servings."""

        def edit():
            plan = sp.plan.__class__.objects.get(pk=sp.plan.pk)
            meal = sp.meals["rice_600"]
            apply_edit(plan, ChangeServings(meal, servings), plan.revision, ctx.deps.edit_actor())

        await sync_to_async(edit)()
        return Step(summary=f"Changed servings to {servings}", changed=["plan"])

    @asks_first(toolset)
    async def delete_account(ctx: RunContext[CallieDeps]) -> Step:
        """Delete the account."""
        ask(ctx, "Delete your account?")
        return Step(summary="Deleted (not really)")

    @toolset.tool(metadata=HEAVY_WORK)
    async def generate_plan(ctx: RunContext[CallieDeps]) -> Step:
        """Heavy work."""
        return Step(summary="Generated")

    monkeypatch.setattr(mcp_server, "callie_tools", toolset)
    return toolset


# --- Tokens ---------------------------------------------------------------------------------


def test_no_token_is_a_401_with_the_metadata_link(client):
    response = rpc(client, None, "tools/list")
    assert response.status_code == 401
    challenge = response["WWW-Authenticate"]
    assert challenge.startswith("Bearer")
    assert "http://localhost:8000/.well-known/oauth-protected-resource/mcp" in challenge


def test_get_and_delete_are_405(client):
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 405


@pytest.mark.parametrize(
    "change",
    [
        {"resource": ()},  # DOT would treat it as unrestricted
        {"resource": ("http://localhost:8000/other",)},
        {"scope": "write"},  # no read
    ],
)
def test_bad_tokens_are_refused(client, sp, change):
    token = give_token(sp.household.owner, **change)
    assert rpc(client, token, "tools/list").status_code in (401, 403)


def test_expired_unknown_and_revoked_tokens_are_refused(client, sp):
    owner = sp.household.owner
    assert rpc(client, "nope", "tools/list").status_code == 401
    token = give_token(owner)
    AccessToken.objects.filter(user=owner).update(expires=timezone.now() - timedelta(seconds=1))
    assert rpc(client, token, "tools/list").status_code == 401
    token = give_token(owner, name="Phone agent")
    assert rpc(client, token, "tools/list").status_code == 200
    agent = ConnectedAgent.objects.get(name="Phone agent")
    revoke_connected_agent(owner, agent.pk)
    assert rpc(client, token, "tools/list").status_code == 401


def test_a_call_marks_the_agent_used(client, sp):
    token = give_token(sp.household.owner)
    rpc(client, token, "tools/list")
    assert ConnectedAgent.objects.get().last_used_at is not None


# --- Tools ----------------------------------------------------------------------------------


def test_the_shared_tool_set_is_served(client, sp):
    token = give_token(sp.household.owner)
    tools = tool_list(client, token)
    served = {
        name
        for name, tool in ai_tools.callie_tools.tools.items()
        if not (tool.metadata or {}).get("heavy_work")
    }
    assert set(tools) == served
    assert {"generate_plan", "rework_plan"}.isdisjoint(tools)
    assert tools["read_usage_left"]["annotations"]["readOnlyHint"] is True
    result = call(client, token, "read_usage_left")
    assert result["structuredContent"]["data"]["plans_left"] == 5


def test_hints_scopes_and_heavy_work(client, sp, fake_tools):
    owner = sp.household.owner
    tools = tool_list(client, give_token(owner))
    assert set(tools) == {"read_plan", "change_servings", "delete_account"}
    assert tools["read_plan"]["annotations"]["readOnlyHint"] is True
    assert tools["change_servings"]["annotations"]["readOnlyHint"] is False
    assert tools["change_servings"]["annotations"]["destructiveHint"] is False
    assert tools["delete_account"]["annotations"]["destructiveHint"] is True
    assert tools["change_servings"]["inputSchema"]["required"] == ["servings"]

    reader = give_token(owner, name="Reader", scope="read")
    assert set(tool_list(client, reader)) == {"read_plan"}
    refused = call(client, reader, "change_servings", {"servings": 3})
    assert refused["isError"] is True
    assert not PlanChange.objects.exists()
    assert call(client, give_token(owner, name="X"), "generate_plan")["isError"] is True


def test_lowering_access_stops_an_older_write_token(client, sp, fake_tools):
    owner = sp.household.owner
    token = give_token(owner)
    connect_agent(owner, ConnectedAgent.objects.get().application, "read")
    assert set(tool_list(client, token)) == {"read_plan"}
    assert call(client, token, "change_servings", {"servings": 3})["isError"] is True
    assert not PlanChange.objects.exists()


def test_household_comes_from_the_token(client, sp, fake_tools, django_user_model):
    from accounts.models import Household

    stranger = django_user_model.objects.create_user("other", "other@example.com")
    Household.objects.create(owner=stranger, name="Strangers")
    mine = call(client, give_token(sp.household.owner), "read_plan")
    theirs = call(client, give_token(stranger, name="Theirs"), "read_plan")
    assert mine["structuredContent"]["data"]["household"] == sp.household.name
    assert theirs["structuredContent"]["data"]["household"] == "Strangers"


def test_edits_show_in_history_under_the_agent_and_undo(client, sp, fake_tools):
    owner = sp.household.owner
    token = give_token(owner)
    before = snapshot(sp.plan)
    result = call(client, token, "change_servings", {"servings": 3})
    assert result["structuredContent"]["changed"] == ["plan"]
    change = PlanChange.objects.get()
    assert (change.actor, change.source, change.agent) == (
        owner,
        ChangeSource.CONNECTED_AGENT,
        "Desk agent",
    )
    sp.plan.refresh_from_db()
    assert snapshot(sp.plan) != before
    undo(sp.plan, sp.plan.revision, ai_tools.Actor(owner, ChangeSource.MANUAL))
    sp.plan.refresh_from_db()
    assert snapshot(sp.plan) == before


def test_history_names_the_agent_after_revoke_and_escapes_it(client, sp, fake_tools):
    """Scenario 11: the saved plan's History shows the client name the user approved."""

    @fake_tools.tool
    async def change_saved_servings(ctx: RunContext[CallieDeps], servings: int) -> Step:
        """Change servings on the saved plan."""

        def edit():
            template = sp.template.__class__.objects.get(pk=sp.template.pk)
            meal = template.meals.first()
            apply_edit(
                template, ChangeServings(meal, servings), template.revision, ctx.deps.edit_actor()
            )

        await sync_to_async(edit)()
        return Step(summary=f"Changed servings to {servings}", changed=["plan"])

    owner = sp.household.owner
    token = give_token(owner, name="<b>Claude</b> Desktop")
    assert call(client, token, "change_saved_servings", {"servings": 5})["isError"] is False
    client.force_login(owner)
    page = client.get(f"/plans/{sp.template.pk}/").content.decode()
    assert "&lt;b&gt;Claude&lt;/b&gt; Desktop (connected agent): set Day 1" in page
    assert "<b>Claude</b>" not in page and "Connected agent:" not in page
    agent = ConnectedAgent.objects.get(household=sp.household)
    revoke_connected_agent(owner, agent.pk)
    agent.application.delete()
    page = client.get(f"/plans/{sp.template.pk}/").content.decode()
    assert "&lt;b&gt;Claude&lt;/b&gt; Desktop (connected agent): set Day 1" in page


def test_bad_arguments_and_unknown_tools_are_errors(client, sp, fake_tools):
    token = give_token(sp.household.owner)
    assert call(client, token, "change_servings", {"servings": "lots"})["isError"] is True
    assert call(client, token, "nope")["isError"] is True
    assert not PlanChange.objects.exists()


def test_tool_failures_are_logged_not_leaked(client, sp, fake_tools, caplog):
    @fake_tools.tool
    async def broken(ctx: RunContext[CallieDeps]) -> Step:
        """Fails inside the database."""
        raise DatabaseError('relation "secret_internal_table" does not exist')

    with caplog.at_level(logging.INFO, logger="ai.mcp.server"):
        result = call(client, give_token(sp.household.owner), "broken")
    assert result["isError"] is True
    text = json.dumps(result)
    assert "secret_internal_table" not in text
    assert "DatabaseError" not in text
    assert result["content"][0]["text"] == mcp_server.TOOL_FAILED
    failure = next(r for r in caplog.records if r.exc_info)
    assert "secret_internal_table" in str(failure.exc_info[1])


def test_each_call_is_logged(client, sp, fake_tools, caplog):
    token = give_token(sp.household.owner)
    with caplog.at_level(logging.INFO, logger="ai.mcp.server"):
        call(client, token, "change_servings", {"servings": 3})
    line = next(r.getMessage() for r in caplog.records if "MCP tool call" in r.getMessage())
    logged = json.loads(line.removeprefix("MCP tool call "))
    assert logged["tool"] == "change_servings"
    assert logged["arguments"] == {"servings": 3}
    assert logged["caller"] == "Desk agent"
    assert logged["error"] is False
    assert "Changed servings to 3" in logged["result"]


def test_asks_first_runs_on_the_agents_call(client, sp, fake_tools):
    result = call(client, give_token(sp.household.owner), "delete_account")
    assert result["structuredContent"]["summary"] == "Deleted (not really)"


def test_no_call_reaches_a_model(client, sp, fake_tools):
    token = give_token(sp.household.owner)
    with mock.patch(
        "pydantic_ai.models.test.TestModel.request", side_effect=AssertionError("model call")
    ):
        tool_list(client, token)
        for name, args in [("read_plan", {}), ("change_servings", {"servings": 2})]:
            assert not call(client, token, name, args).get("isError")


# --- Rate limit ------------------------------------------------------------------------------


def test_each_token_is_rate_limited(client, sp, settings):
    settings.ACCOUNT_RATE_LIMITS = {**settings.ACCOUNT_RATE_LIMITS, "mcp": "3/m/key"}
    token = give_token(sp.household.owner)
    other = give_token(sp.household.owner, name="Other")
    for _ in range(3):
        assert rpc(client, token, "tools/list").status_code == 200
    limited = rpc(client, token, "tools/list")
    assert limited.status_code == 429
    assert limited["Retry-After"] == "60"
    assert rpc(client, other, "tools/list").status_code == 200


def test_made_up_tokens_are_limited_by_ip(client, sp, settings):
    settings.ACCOUNT_RATE_LIMITS = {**settings.ACCOUNT_RATE_LIMITS, "mcp_unknown": "2/m/ip"}
    real = give_token(sp.household.owner)
    assert rpc(client, "made-up-1", "tools/list").status_code == 401
    assert rpc(client, "made-up-2", "tools/list").status_code == 401
    assert rpc(client, "made-up-3", "tools/list").status_code == 429
    assert rpc(client, real, "tools/list").status_code == 200


@pytest.mark.parametrize("method", ["tools/list", "tools/call"])
def test_setup_failures_are_not_leaked(client, sp, fake_tools, monkeypatch, method):
    async def broken(*args):
        raise DatabaseError('relation "secret_internal_table" does not exist')

    monkeypatch.setattr(mcp_server, "_tools", broken)
    params = {"name": "change_servings", "arguments": {}} if method == "tools/call" else None
    response = rpc(client, give_token(sp.household.owner), method, params)
    text = response.content.decode()
    assert "secret_internal_table" not in text
    assert "DatabaseError" not in text
