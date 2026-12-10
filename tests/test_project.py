from django.conf import settings
from django.urls import get_resolver

APPS = ["accounts", "catalog", "planning", "rotation", "ai"]


def test_apps_installed():
    for app in APPS:
        assert app in settings.INSTALLED_APPS


def test_root_urls_include_each_app():
    namespaces = get_resolver().namespace_dict
    for app in APPS:
        assert app in namespaces


def test_dev_tools_off_in_tests():
    assert "debug_toolbar" not in settings.INSTALLED_APPS
    assert "django_browser_reload" not in settings.INSTALLED_APPS
