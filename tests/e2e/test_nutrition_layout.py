"""Nutrition empty week on desktop (#222): the message sits right under the week controls, and the
Ask Callie dock stays centered on the reading column. Skipped without Playwright's Chromium."""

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


def _boxes(live_server, user, width):
    session = SessionStore()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.save()
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": width, "height": 900})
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
        page.goto(f"{live_server.url}/nutrition/")
        page.get_by_text("Nothing planned this week").wait_for()
        boxes = {
            name: page.locator(selector).first.bounding_box()
            for name, selector in {
                "header": ".page .page-header",
                "state": ".nutrition-state",
                "actions": ".nutrition-state .state__actions",
                "dock": ".ask-dock",
            }.items()
        }
        browser.close()
    return boxes


@pytest.fixture
def user():
    return create_account(OnboardingAnswers(), "cook@example.com", "plum-kettle-49", name="Jo")


def test_desktop_empty_week_sits_under_the_week_controls(live_server, user):
    boxes = _boxes(live_server, user, 1440)
    header, state, actions, dock = (boxes[k] for k in ("header", "state", "actions", "dock"))
    header_bottom = header["y"] + header["height"]
    # The message starts just under the header, not halfway down the page.
    assert 0 <= state["y"] - header_bottom <= 32
    assert actions["y"] + actions["height"] < 400
    # Message and dock share the reading column's center.
    state_center = state["x"] + state["width"] / 2
    dock_center = dock["x"] + dock["width"] / 2
    assert abs(state_center - dock_center) <= 1


def test_phone_empty_week_stays_centered_in_the_space(live_server, user):
    boxes = _boxes(live_server, user, 390)
    assert boxes["state"]["height"] >= 24 * 16
