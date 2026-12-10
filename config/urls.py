from allauth.account import views as account_views
from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from accounts import views as accounts_views
from config import views

urlpatterns = [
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
