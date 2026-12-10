"""Shape A: serve /mcp from a plain sync Django view inside Gunicorn (WSGI).

Each request builds an ASGI scope, runs the SDK app in a fresh, short-lived session
manager under async_to_sync, and returns the buffered JSON response. Stateless +
json_response means one POST in, one JSON body out, so nothing needs to outlive the request.
"""

from asgiref.sync import async_to_sync
from django.http import HttpResponse, HttpResponseNotAllowed
from django.views.decorators.csrf import csrf_exempt

from .server import build_app


async def _run(scope, body):
    app = build_app()  # a new StreamableHTTPSessionManager each time; run() is once per instance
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

    # The app's own lifespan enters its session manager (not mcp.session_manager, which
    # another thread may have replaced by now).
    async with app.router.lifespan_context(app):
        await app(scope, receive, send)
    return messages


@csrf_exempt
def mcp_view(request):
    # Stateless: no standalone SSE stream (GET) and no session to DELETE. The spec allows 405.
    # Answering here also keeps a GET from holding a Gunicorn thread open.
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in request.headers.items()
    ]
    scope = {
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
    messages = async_to_sync(_run)(scope, request.body)
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    response = HttpResponse(body, status=start["status"])
    for key, value in start.get("headers", []):
        k = key.decode("latin-1")
        if k.lower() in {"content-length"}:
            continue
        response[k] = value.decode("latin-1")
    return response
