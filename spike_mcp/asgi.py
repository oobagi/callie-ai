"""Shape B: a small ASGI process (uvicorn) that only serves /mcp. nginx routes /mcp here.

Run: uvicorn spike_mcp.asgi:app --port 8001
"""

import contextlib
import os

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from starlette.applications import Starlette  # noqa: E402
from starlette.routing import Mount  # noqa: E402

from .server import build_app, mcp  # noqa: E402

inner = build_app()


@contextlib.asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


app = Starlette(routes=[Mount("/", app=inner)], lifespan=lifespan)
