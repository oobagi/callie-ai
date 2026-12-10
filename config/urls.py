from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from oauth2_provider import urls as oauth2_urls  # spike #63

from config import views
from spike_mcp.views import mcp_view  # spike #63

urlpatterns = [
    # Spike #63: RFC 8414 + RFC 9728 metadata at the root, the rest of DOT under /o/, MCP at /mcp.
    path("", include((oauth2_urls.metadata_urlpatterns, "oauth2_metadata"))),
    path("o/", include("oauth2_provider.urls", namespace="oauth2_provider")),
    path("mcp", mcp_view, name="mcp"),
    path("healthz/", views.healthz, name="healthz"),
    path("server_info/", views.server_info, name="server_info"),
    path("admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("", include("catalog.urls")),
    path("", include("planning.urls")),
    path("", include("rotation.urls")),
    path("", include("ai.urls")),
]

if settings.DEBUG and not settings.TESTING:
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += [path("__reload__/", include("django_browser_reload.urls"))]
    urlpatterns += debug_toolbar_urls()
