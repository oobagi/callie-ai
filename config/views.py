import functools
import json
import logging
import os
import platform
import socket
import urllib.request

import django
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache

logger = logging.getLogger(__name__)

# Only these keys of the geodata response are shown. The handout dumps the whole response.
GEODATA_FIELDS = (
    "ip",
    "city",
    "region",
    "country",
    "country_name",
    "country_code",
    "continent",
    "continent_code",
    "latitude",
    "longitude",
    "timezone",
    "org",
    "isp",
)
GEODATA_CACHE_KEY = "server_info:geodata"
GEODATA_CACHE_SECONDS = 60 * 60


@never_cache
def healthz(request):
    try:
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        logger.warning("Health check: database unavailable", exc_info=True)
        return HttpResponse("database unavailable\n", status=503, content_type="text/plain")
    return HttpResponse("ok\n", content_type="text/plain")


def _fetch_geodata():
    request = urllib.request.Request(
        settings.SERVER_GEODATA_URL, headers={"User-Agent": "callie-server-info"}
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        data = json.load(response)
    # ipapi.co flags errors with "error": true, sometimes with HTTP 200.
    if not isinstance(data, dict) or data.get("error") or data.get("success") is False:
        return None
    return {
        key: data[key]
        for key in GEODATA_FIELDS
        if isinstance(data.get(key), str | int | float) and not isinstance(data.get(key), bool)
    }


def server_geodata():
    """Public location of this server, cached so page views don't hit the lookup service."""
    try:
        cached = cache.get(GEODATA_CACHE_KEY)
    except Exception:
        cached = None
    if cached is not None:
        return cached
    try:
        geodata = _fetch_geodata()
    except Exception:
        logger.warning("Server info: geodata lookup failed", exc_info=True)
        geodata = None
    if geodata is None:
        return {"error": "unavailable"}
    try:
        cache.set(GEODATA_CACHE_KEY, geodata, GEODATA_CACHE_SECONDS)
    except Exception:
        pass
    return geodata


CLOUD_RUN_INSTANCE_URL = "http://metadata.google.internal/computeMetadata/v1/instance/id"


def instance_name() -> str:
    """INSTANCE_NAME if set. On Cloud Run every container's hostname is "localhost", so use the
    revision and the start of the instance id from the metadata server. Else the hostname."""
    if settings.INSTANCE_NAME:
        return settings.INSTANCE_NAME
    revision = os.environ.get("K_REVISION")
    return _cloud_run_instance(revision) if revision else socket.gethostname()


@functools.cache
def _cloud_run_instance(revision: str) -> str:
    request = urllib.request.Request(CLOUD_RUN_INSTANCE_URL, headers={"Metadata-Flavor": "Google"})
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return f"{revision}/{response.read().decode()[:12]}"
    except Exception:
        logger.warning("Server info: instance id lookup failed", exc_info=True)
        return revision


@never_cache
def server_info(request):
    """Allowlisted server and Django facts. Never secrets, credentials, or raw settings."""
    database = settings.DATABASES["default"]
    info = {
        "instance": instance_name(),
        "git_sha": settings.GIT_SHA or None,
        "server_geodata": server_geodata(),
        "django": {
            "version": django.get_version(),
            "debug": settings.DEBUG,
            "allowed_hosts": settings.ALLOWED_HOSTS,
            "csrf_trusted_origins": settings.CSRF_TRUSTED_ORIGINS,
            "secure_ssl_redirect": settings.SECURE_SSL_REDIRECT,
            "behind_https_proxy": bool(getattr(settings, "SECURE_PROXY_SSL_HEADER", None)),
            "session_cookie_secure": settings.SESSION_COOKIE_SECURE,
            "csrf_cookie_secure": settings.CSRF_COOKIE_SECURE,
            "session_engine": settings.SESSION_ENGINE,
            "cache_backend": settings.CACHES["default"]["BACKEND"],
            "database_engine": database["ENGINE"],
            "database_vendor": connection.vendor,
            "time_zone": settings.TIME_ZONE,
            "installed_apps": settings.INSTALLED_APPS,
        },
        "python": platform.python_version(),
        "request_is_secure": request.is_secure(),
    }
    return JsonResponse(info, json_dumps_params={"indent": 2})
