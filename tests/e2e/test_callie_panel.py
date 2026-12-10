"""Browser tests for the Callie panel (#66a), with Playwright against the live test server.

The test plays the worker: it runs each turn's job itself (`execute_run`), so the panel's polling
is what shows the result. Skipped when Playwright's Chromium isn't installed (`make setup`
installs it; the CI e2e job runs these).
"""

import os
import threading
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from procrastinate.contrib.django.models import ProcrastinateJob

from ai.models import GenerationRun, RunState
from ai.work import execute_run
from tests.ai.conftest import make_household

sync_api = pytest.importorskip("playwright.sync_api")

# Playwright's sync API runs an event loop in this thread; the ORM calls here are still sync.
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


@pytest.fixture(autouse=True)
def empty_queue():
    """Transactional tests don't flush procrastinate's unmanaged tables (tests/ai/conftest.py)."""
    yield
    ProcrastinateJob.objects.all().delete()


@pytest.fixture
def home():
    return make_household("browser")


@pytest.fixture
def page(live_server, home):
    session = SessionStore()
    session[SESSION_KEY] = str(home.owner.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = home.owner.get_session_auth_hash()
    session.save()
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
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


def _run_job(pk):
    try:
        execute_run(pk)
    finally:
        connection.close()


def work(home):
    """Run the household's waiting turn job, as the worker would. In its own thread, since
    Playwright's loop runs in this one."""
    run = GenerationRun.objects.filter(household=home, state=RunState.QUEUED).get()
    worker = threading.Thread(target=_run_job, args=(run.pk,))
    worker.start()
    worker.join()
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")
    run.refresh_from_db()
    return run


def test_navigating_mid_turn_keeps_the_turn(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/planner/")
    panel = page.locator("#callie")
    expect(panel).to_be_hidden()

    page.keyboard.press("ControlOrMeta+k")
    expect(panel).to_be_visible()
    expect(page.locator("[data-callie-input]")).to_be_focused()
    expect(panel.get_by_text("Hi, I'm Callie.")).to_be_visible()
    page.locator("[data-callie-input]").fill("Swap Tuesday and Thursday dinners")
    page.keyboard.press("Enter")
    expect(panel.locator(".chat-user__bubble")).to_have_text("Swap Tuesday and Thursday dinners")
    expect(panel.get_by_text("Getting started")).to_be_visible()
    run = GenerationRun.objects.get(household=home)
    assert run.request["context"]["page"] == "planner"

    # Leave mid-turn. The turn runs in the worker, so the next page's panel picks it up.
    page.goto(page.base_url + "/shopping/")
    expect(panel).to_be_hidden()
    page.keyboard.press("ControlOrMeta+k")
    expect(panel.locator(f"#callie-turn-{run.pk}")).to_be_visible()
    expect(panel.get_by_text("Getting started")).to_be_visible()
    work(home)
    expect(panel.get_by_text("Checked this week's usage")).to_be_visible()
    expect(panel.locator(".chat-reply")).to_have_text("Done.")
    expect(panel.get_by_text("Getting started")).to_have_count(0)


def test_confirm_and_escape(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/planner/")
    dock = page.locator("[data-ask-dock]")
    dock.fill("confirm-test")
    dock.press("Enter")
    panel = page.locator("#callie")
    expect(panel.locator(".chat-user__bubble")).to_have_text("confirm-test")
    work(home)
    card = panel.locator(".chat-confirm")
    expect(card.get_by_text("Run the confirm test step?")).to_be_visible()
    card.get_by_role("button", name="Confirm").click()
    expect(card).to_have_count(0)
    work(home)
    expect(panel.get_by_text("Ran the confirm test step")).to_be_visible()

    # Esc closes the open menu first, then Callie.
    panel.get_by_role("button", name="More").click()
    menu = panel.locator(".dropdown-menu")
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()


def test_phone_opens_callie_full_screen_and_back_closes_it(page, home):
    expect = sync_api.expect
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(page.base_url + "/planner/")
    page.locator("[data-ask-dock]").click()
    panel = page.locator("#callie")
    expect(panel).to_be_visible()
    box = panel.bounding_box()
    assert (box["x"], box["y"], box["width"], box["height"]) == (0, 0, 390, 844)
    expect(page.locator("[data-callie-input]")).to_be_focused()
    # One way back to the page: the header's Back. No second Callie button.
    expect(panel.get_by_role("button", name="Minimize")).to_be_hidden()
    panel.get_by_role("button", name="Back").click()
    expect(panel).to_be_hidden()

    # The chip goes with the message unless it's removed.
    page.locator("[data-ask-dock]").click()
    panel.get_by_role("button", name="Don't send Planner").click()
    page.locator("[data-callie-input]").fill("Hi")
    page.keyboard.press("Enter")
    expect(panel.locator(".chat-user__bubble")).to_have_text("Hi")
    assert GenerationRun.objects.get(household=home).request["context"] == {}


def test_the_page_dock_hides_behind_the_open_panel(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/planner/")
    dock = page.locator("[data-callie-dock]")
    expect(dock).to_be_visible()
    before = dock.bounding_box()
    page.keyboard.press("ControlOrMeta+k")
    expect(page.locator("#callie")).to_be_visible()
    expect(dock).to_be_hidden()
    page.keyboard.press("Escape")
    expect(dock).to_be_visible()
    assert dock.bounding_box() == before  # nothing moved


def test_closing_the_callie_page_goes_to_the_planner(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/callie/")
    panel = page.locator("#callie")
    expect(panel).to_be_visible()
    page.keyboard.press("Escape")
    expect(page).to_have_url(page.base_url + "/planner/")
    expect(page.locator("[data-callie-dock]")).to_be_visible()


def test_the_panel_edge_shows_in_dark_mode(page, home):
    page.goto(page.base_url + "/planner/")
    page.evaluate("() => { document.documentElement.dataset.bsTheme = 'dark'; }")
    page.keyboard.press("ControlOrMeta+k")
    sync_api.expect(page.locator("#callie")).to_be_visible()
    edge = page.evaluate(
        "() => { const s = getComputedStyle(document.getElementById('callie'), '::after');"
        " return [s.borderTopWidth, s.borderTopColor, s.zIndex]; }"
    )
    # Penpot's dark --border stroke, drawn over the header so the top edge shows too.
    assert edge == ["1px", "rgb(54, 54, 54)", "2"]
