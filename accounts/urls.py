from django.urls import path

from . import views

app_name = "accounts"

# /join/, /login/, /logout/ and the reset pages are in config/urls.py, under allauth's names.
urlpatterns = [
    path("", views.LandingView.as_view(), name="landing"),
    path("about/", views.AboutView.as_view(), name="about"),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path("dev/components/", views.ComponentsView.as_view(), name="components"),
]
