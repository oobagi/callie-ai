from allauth.account import views as account_views
from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from oauth2_provider import urls as oauth2_urls
from oauth2_provider import views as oauth2_views

from accounts import views as accounts_views
from ai.mcp.views import mcp_view
from config import views

# OAuth for connected agents (docs/ai.md#mcp-server). Callie's consent page and registration
# view replace DOT's. The management, RFC 7592 update, OIDC, device, and introspection views
# stay off.
oauth2_patterns = [
    path("authorize/", accounts_views.ConnectAgentView.as_view(), name="authorize"),
    path("token/", oauth2_views.TokenView.as_view(), name="token"),
    path("revoke_token/", oauth2_views.RevokeTokenView.as_view(), name="revoke-token"),
    path("register/", accounts_views.RegisterClientView.as_view(), name="dcr-register"),
    # DOT reverses this name while registering; RFC 7592 updates stay off.
    path("register/<str:client_id>/", accounts_views.not_found, name="dcr-register-management"),
]

urlpatterns = [
    # RFC 8414 and RFC 9728 metadata live at the site root.
    path("", include((oauth2_urls.metadata_urlpatterns, "oauth2_metadata"))),
    path("o/", include((oauth2_patterns, "oauth2_provider"))),
    # MCP for connected agents: no trailing slash, as clients are given it.
    path("mcp", mcp_view, name="mcp"),
    path("healthz/", views.healthz, name="healthz"),
    path("server_info/", views.server_info, name="server_info"),
    path("admin/", admin.site.urls),
    # Email management comes with Settings (#58); allauth's own page stays closed.
    path("accounts/email/", accounts_views.not_found),
    path("accounts/", include("allauth.urls")),
    # The assignment's page names. They reuse allauth's URL names and come after its include,
    # so reverse() picks these paths and allauth's own views link here.
    path("join/", accounts_views.join, name="account_signup"),
    path("login/", account_views.login, name="account_login"),
    path("logout/", account_views.logout, name="account_logout"),
    # After a reset, go to Log in, which shows the "password changed" message.
    path(
        "login/password-changed/",
        RedirectView.as_view(pattern_name="account_login"),
        name="account_reset_password_from_key_done",
    ),
    path("staff/jobs/", include("config.job_urls")),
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
