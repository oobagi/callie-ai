"""Section layout on desktop (#222, #236). The five tabs share one header line; Shopping, Rotation
and Nutrition center their reading-width content in the pane, with the Ask Callie dock on the same
center. An empty state sits centered over a content skeleton that fills the space under the
header. Skipped without Playwright's Chromium."""

import os
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore

from accounts.models import Household
from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account
from planning.services.shopping import add_custom_item
from tests.test_recipes import ingredient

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

NARROW = {
    "/shopping/": ".shop-empty",
    "/rotation/": ".rotation-empty",
    "/nutrition/": ".nutrition-state",
}
SECTIONS = ["/planner/", "/recipes/", "/shopping/", "/rotation/", "/nutrition/"]
BOXES = """selectors => Object.fromEntries(Object.entries(selectors).map(([name, selector]) => {
  const el = document.querySelector(selector);
  const box = el && el.getBoundingClientRect();
  return [name, box && box.width ? {x: box.x, y: box.y, width: box.width, height: box.height,
    center: box.x + box.width / 2, middle: box.y + box.height / 2, bottom: box.bottom} : null];
}))"""


@pytest.fixture
def user():
    return create_account(OnboardingAnswers(), "cook@example.com", "plum-kettle-49", name="Jo")


@pytest.fixture
def browse(live_server, user):
    """browse(width, path, selectors) -> {name: box} for the signed-in user."""
    session = SessionStore()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.save()
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()

        def boxes(width, path, selectors):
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
            page.goto(f"{live_server.url}{path}")
            page.locator("#main").wait_for()
            found = page.evaluate(BOXES, {"main": "#main", **selectors})
            found["scroll_width"] = page.evaluate("document.documentElement.scrollWidth")
            context.close()
            return found

        yield boxes
        browser.close()


@pytest.mark.parametrize("width", [1440, 992])
@pytest.mark.parametrize("path,state", NARROW.items())
def test_empty_state_is_centered_over_its_skeleton(browse, width, path, state):
    b = browse(
        width,
        path,
        {
            "header": "#main > .page-header",
            "skeleton": ".state-skeleton",
            "state": state,
            "dock": ".ask-dock",
        },
    )
    # The skeleton fills the space from the header down to the dock.
    assert 0 <= b["skeleton"]["y"] - b["header"]["bottom"] <= 32
    assert b["skeleton"]["bottom"] <= b["dock"]["y"]
    assert b["skeleton"]["width"] <= 720
    # The message sits in its middle, not under the header (#236).
    assert abs(b["state"]["middle"] - b["skeleton"]["middle"]) <= 2
    assert b["state"]["y"] - b["header"]["bottom"] > 100
    # Content and dock share the pane's center; the header spans the wide frame.
    assert abs(b["state"]["center"] - b["main"]["center"]) <= 1
    assert abs(b["dock"]["center"] - b["main"]["center"]) <= 1
    assert b["header"]["width"] > b["skeleton"]["width"]


@pytest.mark.parametrize("width", [1440, 992])
def test_the_five_tabs_put_the_title_in_one_spot(browse, width):
    spots = {
        path: browse(width, path, {"title": "#main .page-header__title"})["title"]
        for path in SECTIONS
    }
    xs = {round(box["x"]) for box in spots.values()}
    ys = {round(box["y"]) for box in spots.values()}
    assert len(xs) == 1 and len(ys) == 1, spots


def test_a_populated_list_is_centered_at_reading_width(browse, user):
    add_custom_item(Household.objects.get(owner=user), "Oat milk")
    b = browse(1440, "/shopping/", {"list": ".shop-list", "dock": ".ask-dock"})
    assert b["list"]["width"] == 720
    assert abs(b["list"]["center"] - b["main"]["center"]) <= 1
    assert abs(b["dock"]["center"] - b["main"]["center"]) <= 1


@pytest.mark.parametrize("path,state", NARROW.items())
def test_phone_keeps_the_empty_state_and_fits(browse, path, state):
    b = browse(390, path, {"state": state})
    assert b["scroll_width"] <= 390
    if path == "/nutrition/":
        assert b["state"]["height"] >= 24 * 16


@pytest.mark.parametrize("width", [1440, 992])
@pytest.mark.parametrize("page", ["past", "ingredient", "amount"])
def test_sub_pages_keep_title_breadcrumb_and_content_on_one_edge(browse, user, width, page):
    household = Household.objects.get(owner=user)
    path, content = {
        "past": ("/rotation/past/", ".state-skeleton"),
        "ingredient": (
            f"/ingredients/{ingredient('oat-milk', owner=household, name='Oat milk').pk}/edit/",
            ".recipe-panel",
        ),
        "amount": (
            f"/shopping/edit/?item={add_custom_item(household, 'Oat milk').pk}",
            ".shop-edit-page",
        ),
    }[page]
    b = browse(
        width,
        path,
        {"crumbs": "#main .breadcrumbs", "title": "#main .page-header__title", "content": content},
    )
    edges = [b[name]["x"] for name in ("crumbs", "title", "content") if b[name]]
    assert len(edges) >= 2 and max(edges) - min(edges) <= 1, b
    assert abs(b["content"]["center"] - b["main"]["center"]) <= 1
    if page == "past":
        assert 0 <= b["content"]["y"] - b["title"]["bottom"] <= 48
