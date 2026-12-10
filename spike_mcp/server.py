"""Spike #63: one read-only MCP tool behind django-oauth-toolkit tokens. Throwaway."""

import hashlib

from asgiref.sync import sync_to_async
from django.conf import settings
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from oauth2_provider.models import get_access_token_model
from pydantic import AnyHttpUrl

# Public URL of the endpoint. The token's RFC 8707 resource must match it.
RESOURCE = settings.MCP_RESOURCE_URL  # e.g. http://localhost:8763/mcp
ISSUER = settings.MCP_ISSUER_URL  # e.g. http://localhost:8763


def _load_token(raw: str) -> AccessToken | None:
    checksum = hashlib.sha256(raw.encode()).hexdigest()
    token = (
        get_access_token_model()
        .objects.select_related("user", "application")
        .filter(token_checksum=checksum)
        .first()
    )
    if token is None or token.is_expired() or not token.user_id or not token.user.is_active:
        return None
    if not token.allows_audience(RESOURCE):
        return None
    return AccessToken(
        token=raw,
        client_id=token.application.client_id,
        scopes=token.scope.split(),
        expires_at=int(token.expires.timestamp()),
        resource=RESOURCE,
        subject=str(token.user_id),
        claims={"application_name": token.application.name},
    )


class DjangoOAuthTokenVerifier(TokenVerifier):
    """Look up a django-oauth-toolkit access token. Runs the ORM on Django's thread."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return await sync_to_async(_load_token, thread_sensitive=True)(token)


mcp = MCPServer(
    "Callie (spike)",
    token_verifier=DjangoOAuthTokenVerifier(),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(ISSUER),
        resource_server_url=AnyHttpUrl(RESOURCE),
        required_scopes=["read"],
        validate_token_resource=False,  # checked in _load_token against the DOT row
    ),
)


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
async def whoami() -> dict:
    """Return the signed-in Callie user's id and the connected agent's name."""
    token = get_access_token()
    return {
        "user_id": int(token.subject),
        "client_id": token.client_id,
        "agent": token.claims.get("application_name"),
        "scopes": token.scopes,
    }


def build_app():
    """The SDK's Starlette app: POST /mcp, stateless, JSON responses, bearer auth."""
    return mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # Django already checks Host against ALLOWED_HOSTS before the request gets here.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
