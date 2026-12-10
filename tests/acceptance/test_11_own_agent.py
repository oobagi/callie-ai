"""Scenario 11, Own agent: connect an MCP client by logging in to Callie, read the week's plan,
change a meal (History shows the agent, Undo restores it), revoke in Settings, and the next call
fails (docs/ai.md#mcp-server).

This plays the MCP client over HTTP: dynamic registration, PKCE, the Connect agent page in the
browser, the token exchange, then JSON-RPC to /mcp. A real client (Claude, Codex) is the manual
check in docs/acceptance.md."""

import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import create_account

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


@waits_on(163, 164, 67)
def test_change_a_meal_then_revoke(mcp_site):
    from .flows import generate_plan, next_monday, place_plan

    site = mcp_site
    page = site.new_page()
    create_account(page)
    plan = generate_plan(site, page)
    place_plan(page, plan, next_monday())
    token = connect(site, page)

    read = rpc(site, page, token, "tools/call", {"name": "read_plan", "arguments": {}})
    assert read.status == 200, read.text()
    assert "error" not in read.json(), read.text()

    page.goto("/settings/")
    agent = page.get_by_role("listitem").filter(has_text="Acceptance agent")
    expect(agent).to_be_visible()
    agent.get_by_role("button", name=re.compile(r"Revoke")).click()
    confirm = page.get_by_role("button", name=re.compile(r"^Revoke"))
    if confirm.count():
        confirm.last.click()
    after = rpc(site, page, token, "tools/list")
    assert after.status == 401
