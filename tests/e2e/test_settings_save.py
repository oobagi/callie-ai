"""Settings saves in a real browser (#232, #234). Chromium runs with its back-forward cache on, as
in Chrome, so Back can show a page kept from before a save. Skipped without Playwright's Chromium.
"""

import os
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore

from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account

sync_api = pytest.importorskip("playwright.sync_api")

os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")


def _chromium_installed() -> bool:
    try:
        with sync_api.sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:
        return False


pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(not _chromium_installed(), reason="Playwright Chromium isn't installed"),
]


@pytest.fixture
def page(live_server):
    user = create_account(
        OnboardingAnswers(household_name="Old name"), "cook@example.com", "plum-kettle-49"
    )
    session = SessionStore()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.save()
    with sync_api.sync_playwright() as playwright:
        # Full Chromium (not the headless shell) with Playwright's bfcache switch-off removed.
        browser = playwright.chromium.launch(
            channel="chromium", ignore_default_args=["--disable-back-forward-cache"]
        )
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_cookies(
            [
                {
                    "name": settings.SESSION_COOKIE_NAME,
                    "value": session.session_key,
                    "url": live_server.url,
                }
            ]
        )
        page = context.new_page()
        page.base_url = live_server.url
        yield page
        browser.close()


def _household_row(page):
    return page.locator(".settings-row", has_text="Household name").first.inner_text()


def _back(page):
    # A page restored from the back-forward cache never fires load, so wait for the commit.
    page.go_back(wait_until="commit")
    page.wait_for_timeout(500)


def test_renamed_household_shows_on_settings_even_after_back(page):
    page.goto(f"{page.base_url}/settings/")
    assert "Old name" in _household_row(page)
    page.locator(".settings-row", has_text="Household name").first.click()
    page.fill('input[name="household_name"]', "New name")
    page.locator(".settings-actions").get_by_role("button", name="Save").click()

    page.wait_for_url(f"{page.base_url}/settings/")
    assert "Household saved" in page.locator(".toast-stack").inner_text()
    assert "New name" in _household_row(page)
    assert "New name household" in page.locator(".account-menu__household").inner_text()

    # Back to the edit page, then Back again to the Settings page from before the save.
    _back(page)
    _back(page)
    page.wait_for_url(f"{page.base_url}/settings/", wait_until="commit")
    assert "New name" in _household_row(page)
