"""`/mcp` as a plain Django view in Gunicorn (the #63 decision, docs/ai.md#mcp-server).

Each POST runs the SDK's stateless JSON app once under `async_to_sync` with a fresh server and
session manager, then returns the body. Nothing outlives the request, so any instance can answer.
GET and DELETE are 405: there is no server-to-client stream and no session to end.
"""

import hashlib

from allauth.core import ratelimit
from asgiref.sync import async_to_sync
from django.http import HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from oauth2_provider.models import get_access_token_model
from oauth2_provider.utils import parse_bearer_token

from .server import build_app, build_server

SKIPPED_HEADERS = {"content-length", "transfer-encoding", "connection"}


async def _run(scope, body):
    app = build_app(build_server())
    messages = []
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    async with app.router.lifespan_context(app):
        await app(scope, receive, send)
    return messages


def _scope(request) -> dict:
    headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in request.headers.items()
    ]
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": request.method,
        "scheme": request.scheme,
        "path": "/mcp",
        "raw_path": b"/mcp",
        "root_path": "",
        "query_string": request.META.get("QUERY_STRING", "").encode(),
        "headers": headers,
        "client": (request.META.get("REMOTE_ADDR", ""), 0),
        "server": (request.get_host(), 0),
    }


def _rate_limited(request) -> bool:
    """Per real token (`mcp`), else per client IP (`mcp_unknown`), in the shared database cache.

    Keying made-up tokens by IP keeps them from writing a cache row each.
    """
    raw = parse_bearer_token(request.headers.get("Authorization", ""))
    if raw is None:
        return False  # the SDK answers 401
    checksum = hashlib.sha256(raw.encode()).hexdigest()
    if not get_access_token_model().objects.filter(token_checksum=checksum).exists():
        return not ratelimit.consume(request, action="mcp_unknown")
    return not ratelimit.consume(request, action="mcp", key=checksum)


@csrf_exempt
def mcp_view(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if _rate_limited(request):
        return JsonResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "Slow down."}},
            status=429,
            headers={"Retry-After": "60"},
        )
    messages = async_to_sync(_run)(_scope(request), request.body)
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    response = HttpResponse(body, status=start["status"])
    for key, value in start.get("headers", []):
        name = key.decode("latin-1")
        if name.lower() not in SKIPPED_HEADERS:
            response[name] = value.decode("latin-1")
    return response
