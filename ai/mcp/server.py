"""Callie's MCP server (docs/ai.md#mcp-server).

`/mcp` serves Callie's own tool set (`ai.tools.callie_tools`) to the user's agent, so a tool #31
adds shows up here with no MCP code. Rules:

- The bearer token is a django-oauth-toolkit access token bound to `/mcp`. It names the user, and
  the household comes from them exactly as in the web app. A revoked agent's token is refused.
- Read tools (`reads`) are read-only and the only ones a read-scope token sees. Asks-first tools
  are destructive, so the client confirms them with the user; the call itself counts as the yes.
  Heavy-work tools are left out. Everything else is a write and needs the write scope.
- Edits are recorded as the connected agent (`CallieDeps.agent`), with the same validation,
  revision checks, snapshots, Undo, and History as the app.
- No call reaches a model: tools get a placeholder model that is never asked anything.
- Write tools need both a `write` token and the agent's current access, so lowering an agent to
  read only takes effect on its next call even with an older token.
- A tool that fails for any reason other than `ModelRetry` is logged here and the agent gets a
  plain error, never the exception text. Every call is logged with its tool, arguments, result,
  and caller (docs/ai.md), since an MCP call has no run to hold the log.
"""

import hashlib
import json
import logging
from dataclasses import dataclass, replace
from datetime import timedelta

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from mcp.types import Tool as MCPTool
from oauth2_provider.models import get_access_token_model
from pydantic import AnyHttpUrl, ValidationError
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from accounts.models import AgentScope, ConnectedAgent, Household
from accounts.scoping import Action, acting_household_id, can, role_in

from ..tools import CallieDeps, Step, callie_tools

logger = logging.getLogger(__name__)

# What the agent sees when a tool fails in a way it can't fix.
TOOL_FAILED = "That didn't work on Callie's side. Try again in a minute."
# How much of a result goes into the call log.
LOG_RESULT_CHARS = 500

# How often a connected agent's "last used" time is written, at most.
LAST_USED_EVERY = timedelta(minutes=1)


@dataclass(frozen=True)
class Caller:
    """Who is calling: the user who connected the agent, their household, and the agent.
    `can_write` needs a write scope and a role that may edit."""

    user: object
    household: Household
    agent: ConnectedAgent
    can_write: bool


def _load_token(raw: str) -> AccessToken | None:
    """The SDK's view of a DOT access token, or None to answer 401."""
    checksum = hashlib.sha256(raw.encode()).hexdigest()
    token = (
        get_access_token_model()
        .objects.select_related("user", "application")
        .filter(token_checksum=checksum)
        .first()
    )
    if token is None or token.is_expired() or token.user is None or not token.user.is_active:
        return None
    # DOT treats a token with no `resource` as unrestricted; Callie requires `/mcp`.
    if not token.resource or not token.allows_audience(settings.MCP_RESOURCE_URL):
        return None
    # The agent works in the household its user is in now, with that user's role. An owner who
    # joined another household can't reach their own through it until they leave.
    agent = (
        ConnectedAgent.objects.filter(
            household_id=acting_household_id(token.user, Action.VIEW),
            application=token.application,
            revoked_at=None,
        )
        .only("pk", "last_used_at")
        .first()
    )
    if agent is None:
        return None
    now = timezone.now()
    if agent.last_used_at is None or now - agent.last_used_at > LAST_USED_EVERY:
        ConnectedAgent.objects.filter(pk=agent.pk).update(last_used_at=now)
    return AccessToken(
        token=raw,
        client_id=token.application.client_id,
        scopes=token.scope.split(),
        expires_at=int(token.expires.timestamp()),
        resource=settings.MCP_RESOURCE_URL,
        subject=str(token.user_id),
        claims={"agent_id": agent.pk},
    )


class DjangoTokenVerifier(TokenVerifier):
    """Look up the token in DOT's table. Runs the ORM on Django's thread."""

    async def verify_token(self, token: str) -> AccessToken | None:
        return await sync_to_async(_load_token, thread_sensitive=True)(token)


def _caller_from(token: AccessToken) -> Caller:
    agent = ConnectedAgent.objects.select_related("household").get(pk=token.claims["agent_id"])
    user = get_user_model().objects.get(pk=token.subject)
    role = role_in(user, agent.household)
    if role is None:  # removed since the token was checked
        raise ToolError("Not signed in.")
    return Caller(
        user=user,
        household=agent.household,
        agent=agent,
        can_write="write" in token.scopes
        and agent.scope == AgentScope.WRITE
        and can(role, Action.EDIT),
    )


async def current_caller() -> Caller:
    token = get_access_token()
    if token is None:  # the SDK's auth middleware runs first, so only a misconfiguration
        raise ToolError("Not signed in.")
    return await sync_to_async(_caller_from, thread_sensitive=True)(token)


def run_context(caller: Caller) -> RunContext[CallieDeps]:
    """A tool context for an MCP call. The agent's call is the user's yes for asks-first tools."""
    deps = CallieDeps(
        household=caller.household,
        actor=caller.user,
        caller=caller.agent.name,
        agent=caller.agent.name,
    )
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage(), tool_call_approved=True)


def _kind(metadata) -> str:
    metadata = metadata or {}
    if metadata.get("heavy_work"):
        return "heavy"
    if metadata.get("read_only"):
        return "read"
    return "asks_first" if metadata.get("asks_first") or metadata.get("may_ask") else "write"


async def _tools(caller: Caller, ctx: RunContext[CallieDeps]):
    """The tools this caller may see, by name."""
    tools = await callie_tools.get_tools(ctx)
    return {
        name: tool
        for name, tool in tools.items()
        if _kind(tool.tool_def.metadata) == "read"
        or (caller.can_write and _kind(tool.tool_def.metadata) in ("write", "asks_first"))
    }


def _annotations(kind: str) -> ToolAnnotations:
    return ToolAnnotations(
        read_only_hint=kind == "read",
        destructive_hint=kind == "asks_first",
        open_world_hint=False,
    )


def _result(value) -> CallToolResult:
    if isinstance(value, Step):
        data = value.model_dump(mode="json")
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(data))], structured_content=data
        )
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return CallToolResult(content=[TextContent(type="text", text=text)])


def _error(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


def _log_call(caller: Caller, name: str, arguments, result: CallToolResult) -> None:
    text = "".join(c.text for c in result.content if isinstance(c, TextContent))
    logger.info(
        "MCP tool call %s",
        json.dumps(
            {
                "tool": name,
                "arguments": arguments,
                "result": text[:LOG_RESULT_CHARS],
                "error": bool(result.is_error),
                "caller": caller.agent.name,
                "agent_id": caller.agent.pk,
                "household_id": caller.household.pk,
            },
            default=str,
        ),
    )


async def _load() -> tuple[Caller, RunContext[CallieDeps], dict]:
    """The caller, a tool context, and their tools. An unexpected failure is logged and the
    agent gets a plain error, never the exception text."""
    try:
        caller = await current_caller()
        ctx = run_context(caller)
        return caller, ctx, await _tools(caller, ctx)
    except ToolError:
        raise
    except Exception:
        logger.exception("MCP setup failed")
        raise ToolError(TOOL_FAILED) from None


class CallieMCP(MCPServer):
    """MCPServer whose tools come from `callie_tools` instead of its own registry."""

    async def list_tools(self) -> list[MCPTool]:
        _, _, tools = await _load()
        return [
            MCPTool(
                name=name,
                description=tool.tool_def.description or "",
                input_schema=tool.tool_def.parameters_json_schema,
                annotations=_annotations(_kind(tool.tool_def.metadata)),
            )
            for name, tool in tools.items()
        ]

    async def call_tool(self, name, arguments, context=None) -> CallToolResult:
        caller, ctx, tools = await _load()
        tool = tools.get(name)
        if tool is None:
            raise ToolError(f"Unknown tool: {name}")
        try:
            args = tool.args_validator.validate_python(arguments)
        except ValidationError as error:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors()
            )
            raise ToolError(f"Invalid arguments for {name}: {problems}") from None
        ctx = replace(ctx, tool_name=name)
        try:
            value = await callie_tools.call_tool(name, args, ctx, tool)
        except ModelRetry as retry:
            result = _error(retry.message)
        except Exception:
            logger.exception("MCP tool %s failed for agent %s", name, caller.agent.pk)
            result = _error(TOOL_FAILED)
        else:
            result = _result(value)
        _log_call(caller, name, arguments, result)
        return result

    def _tool_input_schema(self, name: str):
        tool = callie_tools.tools.get(name)
        return None if tool is None else tool.tool_def.parameters_json_schema


def build_server() -> CallieMCP:
    return CallieMCP(
        "Callie",
        instructions=(
            "Callie plans a household's meal prep. Read the plan before changing it; every "
            "change shows in Callie's History under your name and can be undone there."
        ),
        token_verifier=DjangoTokenVerifier(),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.SITE_URL),
            resource_server_url=AnyHttpUrl(settings.MCP_RESOURCE_URL),
            required_scopes=["read"],
            validate_token_resource=False,  # `_load_token` checks the DOT row's resource
        ),
    )


def build_app(server: CallieMCP):
    """The SDK's Starlette app for one request: stateless, JSON responses, bearer auth."""
    return server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # Django has already checked Host against ALLOWED_HOSTS.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
