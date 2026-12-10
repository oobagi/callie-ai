"""OAuth sign-in for connected agents, the Connect agent page, and revoking (#65a)."""

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.cache import cache
from django.http import Http404
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application, Grant, RefreshToken

from accounts.connected_agents import (
    prune_unused_clients,
    revoke_all_connected_agents,
    revoke_connected_agent,
)
from accounts.models import AgentScope, ConnectedAgent
from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account

PASSWORD = "plum-kettle-49"
SITE = "http://localhost:8000"
RESOURCE = f"{SITE}/mcp"
REDIRECT = "http://127.0.0.1:6274/oauth/callback"


@pytest.fixture(autouse=True)
def site(settings, db):
    # The local .env may pin another port; DOT reloads its settings when this changes.
    settings.OAUTH2_PROVIDER = {
        **settings.OAUTH2_PROVIDER,
        "OIDC_ISS_ENDPOINT": SITE,
        "OAUTH2_PROTECTED_RESOURCE_IDENTIFIER": RESOURCE,
    }
    cache.clear()  # registration rate limits live in the database cache
    yield
    cache.clear()


@pytest.fixture
def owner(db):
    return create_account(OnboardingAnswers(), "cook@example.com", PASSWORD)


@pytest.fixture
def stranger(db):
    return create_account(OnboardingAnswers(), "other@example.com", PASSWORD)


def register(client, name="Claude", redirect=REDIRECT, **metadata):
    body = {
        "client_name": name,
        "redirect_uris": [redirect],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        **metadata,
    }
    return client.post("/o/register/", json.dumps(body), content_type="application/json")


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge.rstrip(b"=").decode()


def authorize_url(client_id, challenge, scope="read write"):
    return (
        f"/o/authorize/?response_type=code&client_id={client_id}&redirect_uri={REDIRECT}"
        f"&scope={scope.replace(' ', '+')}&state=xyz&code_challenge={challenge}"
        f"&code_challenge_method=S256&resource={RESOURCE}"
    )


def approve(client, user, *, name="Claude", scope="read write", access="write", allow=True):
    """Register a client, sign in, and submit the Connect agent page. Returns (client_id, ...)."""
    client_id = register(client, name).json()["client_id"]
    verifier, challenge = pkce()
    client.force_login(user)
    page = client.get(authorize_url(client_id, challenge, scope))
    assert page.status_code == 200
    data = {field.name: field.value() or "" for field in page.context["form"].hidden_fields()}
    data["access"] = access
    if allow:
        data["allow"] = "1"
    response = client.post("/o/authorize/", data)
    return client_id, verifier, response


def exchange(client, client_id, verifier, response):
    code = parse_qs(urlsplit(response["Location"]).query)["code"][0]
    return client.post(
        "/o/token/",
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": RESOURCE,
        },
    )


# --- Metadata and registration ---------------------------------------------------------------


def test_metadata_pins_the_site_url(client):
    server = client.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == SITE
    assert server["authorization_endpoint"] == f"{SITE}/o/authorize/"
    assert server["registration_endpoint"] == f"{SITE}/o/register/"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["response_types_supported"] == ["code"]
    assert "none" in server["token_endpoint_auth_methods_supported"]
    resource = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == RESOURCE
    assert resource["authorization_servers"] == [SITE]
    assert resource["scopes_supported"] == ["read", "write"]


def test_management_and_oidc_views_stay_off(client):
    for path in ("/o/applications/", "/o/authorized_tokens/", "/o/userinfo/", "/o/introspect/"):
        assert client.get(path).status_code == 404


def test_open_registration_makes_a_public_client(client):
    response = register(client)
    assert response.status_code == 201
    app = Application.objects.get(client_id=response.json()["client_id"])
    assert (app.name, app.client_type, app.user) == ("Claude", "public", None)
    # No RFC 7592 updates: no registration token, no management URL.
    assert "registration_access_token" not in response.json()
    assert "registration_client_uri" not in response.json()
    assert not AccessToken.objects.exists()
    assert client.put(f"/o/register/{app.client_id}/").status_code == 404


@pytest.mark.parametrize(
    "metadata",
    [
        {"grant_types": ["client_credentials"], "token_endpoint_auth_method": "client_secret_post"},
        {"grant_types": ["authorization_code", "password"]},
        {"grant_types": ["urn:ietf:params:oauth:grant-type:device_code"]},
        {"grant_types": []},
        {"response_types": ["token"]},
    ],
)
def test_only_the_code_flow_registers(client, metadata):
    response = register(client, **metadata)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_client_metadata"
    assert not Application.objects.exists()


def test_client_credentials_never_gets_a_token(client):
    register(client, grant_types=["client_credentials"])
    response = client.post("/o/token/", {"grant_type": "client_credentials", "client_id": "x"})
    assert response.status_code in (400, 401)
    assert not AccessToken.objects.exists()


@pytest.mark.parametrize(
    "redirect",
    ["http://localhost:33418/callback", "http://[::1]/cb", "https://claude.ai/api/mcp/auth"],
)
def test_https_and_loopback_redirects_register(client, redirect):
    assert register(client, redirect=redirect).status_code == 201


@pytest.mark.parametrize(
    "redirect",
    [
        "http://evil.example.com/cb",
        "https://ok.example/cb http://evil.example.com/cb",
        "http://[::1]@evil.example.com/cb",
        "http://evil.example.com\\@127.0.0.1/cb",
        "http://user@127.0.0.1/cb",
        "https://ok.example\\@evil.example.com/cb",
        "http://[::1/cb",
    ],
)
def test_http_redirect_must_be_loopback(client, redirect):
    response = register(client, redirect=redirect)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"
    assert not Application.objects.exists()


def test_registration_is_rate_limited_per_ip(client):
    for _ in range(10):
        assert register(client).status_code == 201
    response = register(client)
    assert response.status_code == 429
    assert Application.objects.count() == 10


# --- Connect agent page ----------------------------------------------------------------------


def test_logged_out_visitor_logs_in_first(client):
    client_id = register(client).json()["client_id"]
    url = authorize_url(client_id, pkce()[1])
    response = client.get(url)
    assert response.status_code == 302
    assert response["Location"].startswith("/login/?next=")


def test_page_names_the_agent_and_offers_both_scopes(client, owner):
    client_id = register(client, name="<b>Claude</b>").json()["client_id"]
    client.force_login(owner)
    response = client.get(authorize_url(client_id, pkce()[1]))
    html = response.content.decode()
    assert "&lt;b&gt;Claude&lt;/b&gt; wants to connect to your Callie account" in html
    assert "<b>Claude</b>" not in html
    assert "Signed in as cook@example.com" in html
    # A no-referrer policy makes browsers send `Origin: null`, which fails Django's CSRF check.
    assert 'name="referrer"' not in html
    assert 'value="read"' in html and 'value="write"' in html
    assert html.count("checked") == 1 and 'value="write" checked' in html


def test_read_request_offers_read_only(client, owner):
    client_id = register(client).json()["client_id"]
    client.force_login(owner)
    html = client.get(authorize_url(client_id, pkce()[1], scope="read")).content.decode()
    assert 'value="read" checked' in html
    assert 'value="write"' not in html


def test_plain_pkce_is_refused_before_consent(client, owner):
    client_id = register(client).json()["client_id"]
    client.force_login(owner)
    url = authorize_url(client_id, "x" * 43).replace("method=S256", "method=plain")
    response = client.get(url)
    assert response.status_code == 400
    assert "must use PKCE S256" in response.content.decode()


def test_unknown_client_shows_the_error_page(client, owner):
    client.force_login(owner)
    response = client.get(authorize_url("nope", pkce()[1]))
    assert response.status_code == 400
    assert "That connect link didn&#x27;t work" in response.content.decode()


def test_allow_read_and_write_issues_a_token_bound_to_mcp(client, owner):
    client_id, verifier, response = approve(client, owner)
    assert response.status_code == 302
    assert response["Location"].startswith(REDIRECT)
    token = exchange(client, client_id, verifier, response).json()
    assert token["scope"] == "read write"
    assert "refresh_token" in token
    access = AccessToken.objects.get(user=owner)
    assert access.allows_audience(RESOURCE)
    # Stored as checksums only; the raw tokens are never in the database.
    assert access.token == "" and access.token_checksum
    assert RefreshToken.objects.get(user=owner).token == ""
    agent = ConnectedAgent.objects.get()
    assert (agent.household, agent.name, agent.scope) == (owner.household, "Claude", "read write")
    assert agent.revoked_at is None


def test_owner_can_lower_the_scope_to_read(client, owner):
    client_id, verifier, response = approve(client, owner, access="read")
    assert exchange(client, client_id, verifier, response).json()["scope"] == "read"
    assert ConnectedAgent.objects.get().scope == AgentScope.READ


def test_write_cannot_exceed_the_request(client, owner):
    client_id, verifier, response = approve(client, owner, scope="read", access="write")
    assert exchange(client, client_id, verifier, response).json()["scope"] == "read"


def test_cancel_sends_access_denied_and_connects_nothing(client, owner):
    _, _, response = approve(client, owner, allow=False)
    query = parse_qs(urlsplit(response["Location"]).query)
    assert query["error"] == ["access_denied"]
    assert query["state"] == ["xyz"]
    assert not ConnectedAgent.objects.exists()
    assert not Grant.objects.exists()


def test_a_user_with_no_household_cannot_connect(client, django_user_model):
    staff = django_user_model.objects.create_user("staff", "staff@example.com", PASSWORD)
    _, _, response = approve(client, staff)
    assert response.status_code == 404
    assert not Grant.objects.exists()


# --- Revoking -------------------------------------------------------------------------------


def connected(client, user, name="Claude"):
    client_id, verifier, response = approve(client, user, name=name)
    token = exchange(client, client_id, verifier, response).json()
    return ConnectedAgent.objects.get(household=user.household, name=name), token


def test_revoke_ends_access_and_keeps_the_row(client, owner):
    agent, token = connected(client, owner)
    other, _ = connected(client, owner, name="ChatGPT")
    revoke_connected_agent(owner, agent.pk)
    agent.refresh_from_db()
    assert agent.revoked_at is not None
    assert not AccessToken.objects.filter(user=owner, application=agent.application).exists()
    assert not RefreshToken.objects.filter(application=agent.application, revoked=None).exists()
    refreshed = client.post(
        "/o/token/",
        {
            "grant_type": "refresh_token",
            "refresh_token": token["refresh_token"],
            "client_id": agent.application.client_id,
        },
    )
    assert refreshed.status_code == 400
    assert AccessToken.objects.filter(application=other.application).exists()
    revoke_connected_agent(owner, agent.pk)  # repeat is fine


def test_another_households_agent_is_a_404(client, owner, stranger):
    agent, _ = connected(client, owner)
    for user in (stranger, None):
        with pytest.raises(Http404):
            revoke_connected_agent(user, agent.pk)
    assert AccessToken.objects.filter(user=owner).exists()


def test_approving_again_un_revokes(client, owner):
    agent, _ = connected(client, owner)
    revoke_connected_agent(owner, agent.pk)
    verifier, challenge = pkce()
    page = client.get(authorize_url(agent.application.client_id, challenge))
    data = {field.name: field.value() or "" for field in page.context["form"].hidden_fields()}
    client.post("/o/authorize/", {**data, "access": "read", "allow": "1"})
    agent.refresh_from_db()
    assert (agent.revoked_at, agent.scope) == (None, "read")
    assert ConnectedAgent.objects.count() == 1


def test_revoke_all_ends_every_token_for_the_user(client, owner, stranger):
    connected(client, owner)
    connected(client, owner, name="ChatGPT")
    connected(client, stranger)
    assert revoke_all_connected_agents(owner) == 2
    assert not AccessToken.objects.filter(user=owner).exists()
    assert not RefreshToken.objects.filter(user=owner, revoked=None).exists()
    assert not ConnectedAgent.objects.filter(household__owner=owner, revoked_at=None).exists()
    assert AccessToken.objects.filter(user=stranger).exists()


def test_prune_drops_old_clients_nobody_approved(client, owner):
    agent, _ = connected(client, owner)
    unused = Application.objects.get(client_id=register(client, name="Spam").json()["client_id"])
    fresh = Application.objects.get(client_id=register(client, name="New").json()["client_id"])
    Application.objects.filter(pk__in=[agent.application_id, unused.pk]).update(
        created=timezone.now() - timedelta(days=2)
    )
    assert prune_unused_clients() == 1
    assert set(Application.objects.values_list("pk", flat=True)) == {
        agent.application_id,
        fresh.pk,
    }
