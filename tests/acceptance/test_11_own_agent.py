"""Scenario 11, Own agent: connect an MCP client by logging in to Callie, read the week's plan,
change a meal (History shows the agent, Undo restores it), revoke in Settings, and the next call
fails (docs/ai.md#mcp-server).

This plays the MCP client over HTTP: dynamic registration, PKCE, the Connect agent page in the
browser, the token exchange, then JSON-RPC to /mcp. A real client (Claude, Codex) is the manual
check in docs/acceptance.md."""

import base64
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import create_account, plan_account, plan_id

REDIRECT = "http://127.0.0.1:6274/oauth/callback"
MCP_VERSION = "2025-11-25"


@pytest.fixture
def mcp_site(site, request):
    """Locally, point the OAuth issuer and the MCP resource at the live server's port."""
    if not site.hosted:
        settings = request.getfixturevalue("settings")
        settings.MCP_RESOURCE_URL = f"{site.url}/mcp"
        settings.OAUTH2_PROVIDER = {
            **settings.OAUTH2_PROVIDER,
            "OIDC_ISS_ENDPOINT": site.url,
            "OAUTH2_PROTECTED_RESOURCE_IDENTIFIER": f"{site.url}/mcp",
        }
    return site


def connect(site, page, access="Read and write") -> str:
    """Register a client, approve it on the Connect agent page, and return an access token."""
    api = page.context.request
    registered = api.post(
        f"{site.url}/o/register/",
        data={
            "client_name": "Acceptance agent",
            "redirect_uris": [REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert registered.status == 201, registered.text()
    client_id = registered.json()["client_id"]
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    resource = f"{site.url}/mcp"

    page.goto(
        f"/o/authorize/?response_type=code&client_id={client_id}&redirect_uri={quote(REDIRECT)}"
        f"&scope=read+write&state=accept&code_challenge={challenge}"
        f"&code_challenge_method=S256&resource={quote(resource)}"
    )
    page.locator("label").filter(has_text=access).first.click()
    # The agent's callback isn't listening; the redirect request itself carries the code.
    with page.expect_request(lambda request: request.url.startswith(REDIRECT)) as landed:
        page.get_by_role("button", name="Allow").click()
    code = parse_qs(urlsplit(landed.value.url).query)["code"][0]

    token = api.post(
        f"{site.url}/o/token/",
        form={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": resource,
        },
    )
    assert token.status == 200, token.text()
    return token.json()["access_token"]


def rpc(site, page, token, method, params=None):
    return page.context.request.post(
        f"{site.url}/mcp",
        data={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": MCP_VERSION,
        },
    )


def test_connect_and_list_tools(mcp_site):
    site = mcp_site
    page = site.new_page()
    create_account(page)
    token = connect(site, page)
    response = rpc(site, page, token, "tools/list")
    assert response.status == 200, response.text()
    tools = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert tools, "no tools served"

    # No token: 401 with the metadata link.
    bare = page.context.request.post(f"{site.url}/mcp", data={"jsonrpc": "2.0", "id": 1})
    assert bare.status == 401


def call(site, page, token, name, **arguments):
    """Call one MCP tool; fail on a JSON-RPC error or a tool error (`isError`)."""
    response = rpc(site, page, token, "tools/call", {"name": name, "arguments": arguments})
    assert response.status == 200, response.text()
    body = response.json()
    assert "error" not in body, body
    result = body["result"]
    assert not result.get("isError"), result
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def change_chicken_bowl_servings(site, page, token, pk):
    plan = call(site, page, token, "read_plan", plan_id=pk, saved=True)["data"]
    [bowl] = [m for m in plan["meals"] if m["title"] == "Chicken and vegetable rice bowl"]
    assert bowl["servings"] is None
    changed = call(
        site,
        page,
        token,
        "change_meal_servings",
        plan_id=pk,
        saved=True,
        revision=plan["revision"],
        meal_id=bowl["meal_id"],
        servings=6,
    )
    assert changed["data"]["revision"] > plan["revision"]
    return bowl["meal_id"]


def servings_of(site, page, token, pk, meal_id):
    plan = call(site, page, token, "read_plan", plan_id=pk, saved=True)["data"]
    return next(m["servings"] for m in plan["meals"] if m["meal_id"] == meal_id)


@pytest.mark.costly  # needs a plan; hosted that means a real generation
def test_agent_changes_a_meal_history_shows_it_and_undo_restores(mcp_site):
    site = mcp_site
    page = site.new_page()
    _, plan = plan_account(site, page)
    pk = plan_id(plan)
    token = connect(site, page)
    meal_id = change_chicken_bowl_servings(site, page, token, pk)
    assert servings_of(site, page, token, pk, meal_id) == 6

    page.goto(plan)
    history = page.get_by_role("region", name="History")
    expect(history.get_by_role("listitem").first).to_contain_text(
        re.compile(r"Connected agent|Acceptance agent")
    )
    page.get_by_role("main").get_by_role("button", name="Undo").first.click()
    expect(page).to_have_url(re.compile(rf"/plans/{pk}/"))
    assert servings_of(site, page, token, pk, meal_id) is None


@pytest.mark.costly
@waits_on("a History row that names the agent (docs/ai.md#mcp-server); no PR yet")
def test_history_names_the_agent(mcp_site):
    site = mcp_site
    page = site.new_page()
    _, plan = plan_account(site, page)
    token = connect(site, page)
    change_chicken_bowl_servings(site, page, token, plan_id(plan))
    page.goto(plan)
    history = page.get_by_role("region", name="History")
    expect(history.get_by_role("listitem").first).to_contain_text("Acceptance agent")


@pytest.mark.local_only
def test_revoked_agent_is_refused(mcp_site):
    """The server side of Revoke, today. The Settings button is the next test."""
    from accounts.connected_agents import revoke_connected_agent
    from accounts.models import ConnectedAgent

    site = mcp_site
    page = site.new_page()
    create_account(page)
    token = connect(site, page)
    assert rpc(site, page, token, "tools/list").status == 200
    agent = ConnectedAgent.objects.get(name="Acceptance agent")
    revoke_connected_agent(agent.household.owner, agent.pk)
    assert rpc(site, page, token, "tools/list").status == 401


@waits_on("issue #67")
def test_revoke_in_settings_refuses_the_next_call(mcp_site):
    site = mcp_site
    page = site.new_page()
    create_account(page)
    token = connect(site, page)
    assert rpc(site, page, token, "tools/list").status == 200

    page.goto("/settings/")
    agent = page.get_by_role("listitem").filter(has_text="Acceptance agent")
    expect(agent).to_be_visible()
    agent.get_by_role("button", name=re.compile(r"Revoke")).click()
    confirm = page.get_by_role("button", name=re.compile(r"^Revoke"))
    if confirm.count():
        confirm.last.click()
    assert rpc(site, page, token, "tools/list").status == 401
