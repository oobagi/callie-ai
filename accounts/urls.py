from django.urls import path

from . import views

app_name = "accounts"

# /join/, /login/, /logout/ and the reset pages are in config/urls.py, under allauth's names.
urlpatterns = [
    path("", views.LandingView.as_view(), name="landing"),
    path("about/", views.AboutView.as_view(), name="about"),
    path("onboarding/", views.onboarding, name="onboarding"),
    path("onboarding/done/", views.onboarding_done, name="onboarding_done"),
    path("onboarding/<slug:step>/", views.onboarding_step, name="onboarding_step"),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path("dev/components/", views.ComponentsView.as_view(), name="components"),
]
