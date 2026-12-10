from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from config import views

urlpatterns = [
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
