"""Browser tests for the Callie panel (#66a, #66b), with Playwright against the live test server.

The test plays the worker: it runs each turn's job itself (`execute_run`), so the panel's polling
is what shows the result. Skipped when Playwright's Chromium isn't installed (`make setup`
installs it; the CI e2e job runs these).
"""

import os
import re
import threading
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from procrastinate.contrib.django.models import ProcrastinateJob
from pydantic_ai.messages import ToolCallPart

from ai.models import GenerationRun, RunState
from ai.work import execute_run
from planning.models import Meal
from tests.ai.conftest import make_household
from tests.ai.test_chat_states import onboarded
from tests.ai.test_plan_tools import last_returns, scripted
from tests.helpers import sample_plan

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
    yield from signed_in(live_server, home)


def signed_in(live_server, household):
    """A 1440 wide browser page signed in as the household's owner."""
    session = SessionStore()
    session[SESSION_KEY] = str(household.owner.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = household.owner.get_session_auth_hash()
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


def settle(page):
    """Wait for the panel's motion (an entrance or a view transition) to finish."""
    page.wait_for_function(
        "!document.documentElement.classList.contains('callie-morph')"
        " && document.getAnimations().every(a => a.playState !== 'running')"
    )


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

    # Leave mid-turn. The turn runs in the worker, so the next page's panel, still open, picks it
    # up.
    page.goto(page.base_url + "/shopping/")
    expect(panel).to_be_visible()
    expect(panel.locator(f"#callie-turn-{run.pk}")).to_be_visible()
    expect(panel.get_by_text("Getting started")).to_be_visible()
    work(home)
    expect(panel.get_by_text("Checked this week's usage")).to_be_visible()
    expect(panel.locator(".chat-reply")).to_have_text("Done.")
    expect(panel.get_by_text("Getting started")).to_have_count(0)


def test_a_message_sent_before_the_thread_loads_is_kept(page, home):
    """A fast user sends before the thread has loaded. The message waits for the thread, then
    sends, so the thread landing doesn't wipe it."""
    expect = sync_api.expect
    held = []
    page.route("**/ai/chat/thread/", lambda route: held.append(route))
    sent = []
    page.on("request", lambda request: request.method == "POST" and sent.append(request.url))
    page.goto(page.base_url + "/planner/")
    page.keyboard.press("ControlOrMeta+k")
    panel = page.locator("#callie")
    expect(panel).to_be_visible()
    while not held:  # the thread request is out and held
        page.wait_for_timeout(50)
    page.locator("[data-callie-input]").fill("Swap Tuesday and Thursday dinners")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    assert sent == []  # waits for the thread
    expect(page.locator("[data-callie-input]")).to_have_value("Swap Tuesday and Thursday dinners")

    held[0].continue_()
    expect(panel.locator(".chat-user__bubble")).to_have_text("Swap Tuesday and Thursday dinners")
    expect(panel.get_by_text("Getting started")).to_be_visible()
    expect(page.locator("[data-callie-input]")).to_have_value("")
    assert GenerationRun.objects.filter(household=home).count() == 1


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
    settle(page)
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


# #66b: the panel's saved state, the minimized dock, live updates, and the card's Undo.


def test_side_and_open_state_survive_navigation_and_reload(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/planner/")
    panel = page.locator("#callie")
    page.keyboard.press("ControlOrMeta+k")
    expect(panel).to_be_visible()
    settle(page)
    right = panel.bounding_box()["x"]
    panel.get_by_role("button", name="Move Callie to the other side").click()
    expect(page.locator("html")).to_have_class(re.compile(r"\bcallie-left\b"))
    settle(page)
    left = panel.bounding_box()["x"]
    assert left < right

    # The next page and a reload show it open on the left, in place from the first paint.
    page.goto(page.base_url + "/shopping/")
    expect(panel).to_be_visible()
    assert panel.bounding_box()["x"] == left
    page.reload()
    expect(panel).to_be_visible()
    assert panel.bounding_box()["x"] == left
    expect(panel.get_by_text("Move to right", exact=True)).to_have_count(1)

    # Minimized stays minimized, and the side is kept for next time.
    panel.get_by_role("button", name="Minimize").click()
    expect(panel).to_be_hidden()
    page.goto(page.base_url + "/planner/")
    expect(panel).to_be_hidden()
    page.reload()
    expect(panel).to_be_hidden()
    page.keyboard.press("ControlOrMeta+k")
    expect(panel).to_be_visible()
    settle(page)
    assert panel.bounding_box()["x"] == left


def test_minimized_dock_shows_the_turn_then_the_reply(page, home):
    expect = sync_api.expect
    page.goto(page.base_url + "/planner/")
    dock = page.locator("[data-callie-dock]")
    before = dock.bounding_box()
    field = page.locator("[data-ask-dock]")
    field.fill("What's left this week?")
    field.press("Enter")
    panel = page.locator("#callie")
    expect(panel.get_by_text("Getting started")).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()

    # Working, on this page and the next.
    status = dock.locator("[data-callie-status]")
    expect(status).to_contain_text("Callie is working...")
    page.goto(page.base_url + "/shopping/")
    expect(status).to_contain_text("Callie is working...")
    assert dock.bounding_box()["height"] == before["height"]  # same size, nothing moves
    work(home)
    expect(status).to_contain_text("Callie replied")
    expect(dock.locator(".ask-dock__dot")).to_be_visible()

    # Opening Callie clears it.
    status.click()
    expect(panel.locator(".chat-reply")).to_have_text("Done.")
    page.keyboard.press("Escape")
    expect(status).to_be_hidden()
    expect(page.locator("[data-ask-dock]")).to_be_visible()


def test_panel_motion_is_instant_with_reduced_motion(page, home):
    expect = sync_api.expect
    page.emulate_media(reduced_motion="reduce")
    page.goto(page.base_url + "/planner/")
    page.keyboard.press("ControlOrMeta+k")
    panel = page.locator("#callie")
    expect(panel).to_be_visible()
    duration = panel.evaluate("el => getComputedStyle(el).animationDuration")
    assert duration in ("0s", "0ms")
    panel.get_by_role("button", name="Move Callie to the other side").click()
    # No view transition with reduced motion: the class flips at once.
    assert page.evaluate("document.documentElement.classList.contains('callie-morph')") is False

    page.emulate_media(reduced_motion="no-preference")
    page.reload()
    panel.get_by_role("button", name="Minimize").click()
    expect(panel).to_be_hidden()
    settle(page)
    page.keyboard.press("ControlOrMeta+k")
    assert panel.evaluate("el => getComputedStyle(el).animationDuration") == "0.2s"


@pytest.fixture
def planned(live_server, monkeypatch):
    """A household with a dated plan (Mon Dec 14 has a snack, meal 7004), signed in, and a
    scripted Callie that deletes that snack."""
    sp = sample_plan()

    def plan(messages):
        if last_returns(messages):
            return None
        args = {"plan_id": sp.plan.pk, "revision": 1, "meal_id": 7004}
        return [ToolCallPart("delete_meal", args)]

    scripted(monkeypatch, plan)
    for page in signed_in(live_server, sp.household):
        page.sp = sp
        yield page


def test_a_turn_updates_the_page_behind_and_the_card_undoes_it(planned):
    expect = sync_api.expect
    page = planned
    sp = page.sp
    page.goto(page.base_url + "/planner/?date=2026-12-14")
    snack = page.locator('.meal-list [data-meal-id="7004"]')
    expect(snack).to_be_visible()
    field = page.locator("[data-ask-dock]")
    field.fill("Drop Monday's snack")
    field.press("Enter")
    panel = page.locator("#callie")
    expect(panel.get_by_text("Getting started")).to_be_visible()
    page.evaluate("window.notReloaded = true")
    work(sp.household)

    # The snack leaves the page without a reload.
    expect(panel.get_by_text("What changed")).to_be_visible()
    expect(snack).to_have_count(0)
    assert page.evaluate("window.notReloaded") is True

    # The card's Undo brings it back, tinted.
    card = panel.locator(".chat-changes")
    expect(card.get_by_text("Undo reverts this turn")).to_be_visible()
    card.get_by_role("button", name="Undo").click()
    expect(card.get_by_text("Undone.")).to_be_visible()
    expect(snack).to_be_visible()
    expect(snack).to_have_class(re.compile(r"\bcallie-changed\b"))
    assert page.evaluate("window.notReloaded") is True
    assert Meal.objects.filter(pk=7004).exists()


def test_a_form_being_edited_gets_the_banner_instead(planned):
    expect = sync_api.expect
    page = planned
    sp = page.sp
    page.goto(page.base_url + "/planner/?date=2026-12-14")
    region = page.locator(".meal-list[data-callie-refresh]")
    # A form in the part Callie changes, mid-edit.
    region.evaluate(
        """el => el.insertAdjacentHTML('afterbegin',
          '<li><form><input name="note" aria-label="Note" value=""></form></li>')"""
    )
    page.get_by_label("Note").fill("half typed")
    page.locator("[data-ask-dock]").fill("Drop Monday's snack")
    page.locator("[data-ask-dock]").press("Enter")
    expect(page.locator("#callie").get_by_text("Getting started")).to_be_visible()
    work(sp.household)

    banner = page.locator("[data-callie-banner]")
    expect(banner).to_contain_text("Callie changed this plan while you were editing.")
    expect(page.get_by_label("Note")).to_have_value("half typed")
    expect(page.locator('.meal-list [data-meal-id="7004"]')).to_be_visible()

    banner.get_by_role("button", name="Refresh").click()
    expect(banner).to_have_count(0)
    expect(page.locator('.meal-list [data-meal-id="7004"]')).to_have_count(0)
    expect(page.get_by_label("Note")).to_have_count(0)


def changed(page, *parts):
    """What a finished turn's response tells the page (the HX-Trigger event)."""
    page.evaluate(
        "parts => document.body.dispatchEvent("
        "new CustomEvent('callie:changed', {bubbles: true, detail: {changed: parts}}))",
        list(parts),
    )


@pytest.fixture
def settled(live_server):
    """A signed-in household that finished onboarding, as the settings pages need."""
    user = onboarded()
    for page in signed_in(live_server, user.household):
        page.home = user.household
        yield page


def test_settings_update_after_a_turn_without_a_reload(settled):
    expect = sync_api.expect
    page = settled
    home = page.home
    page.goto(page.base_url + "/settings/")
    page.evaluate("window.notReloaded = true")
    row = page.locator(".settings-row", has_text="Household name")
    home.name = "Lake house"
    home.save(update_fields=["name"])
    changed(page, "household")
    expect(row).to_contain_text("Lake house")
    expect(row).to_have_class(re.compile(r"\bcallie-changed\b"))
    assert page.evaluate("window.notReloaded") is True


def send_from_panel(page, text):
    page.keyboard.press("ControlOrMeta+k")
    page.locator("[data-callie-input]").fill(text)
    page.keyboard.press("Enter")


@pytest.mark.trial
def test_usage_matches_in_chat_and_settings_after_each_send(settled):
    """#224: the chat's trial line and both Settings views count each message without a
    reload, and a Settings form being typed in is left alone."""
    expect = sync_api.expect
    page = settled
    home = page.home
    panel = page.locator("#callie")
    trial = panel.locator("#callie-trial")
    messages = page.locator(".usage-meter", has_text="Free messages")

    page.goto(page.base_url + "/settings/")
    page.evaluate("window.notReloaded = true")
    expect(messages).to_contain_text("0 of 15 used")
    send_from_panel(page, "What's left this week?")
    expect(trial).to_have_text("1 plan and 14 messages left in your free trial.")
    expect(messages).to_contain_text("1 of 15 used")
    work(home)
    expect(panel.locator(".chat-reply")).to_have_text("Done.")
    expect(trial).to_have_text("1 plan and 14 messages left in your free trial.")
    expect(messages).to_contain_text("1 of 15 used")
    assert page.evaluate("window.notReloaded") is True

    page.goto(page.base_url + "/settings/plan/")
    page.evaluate("window.notReloaded = true")
    send_from_panel(page, "And now?")
    expect(trial).to_have_text("1 plan and 13 messages left in your free trial.")
    expect(messages).to_contain_text("2 of 15 used")
    work(home)
    expect(panel.locator(".chat-reply")).to_have_count(2)
    expect(messages).to_contain_text("2 of 15 used")
    assert page.evaluate("window.notReloaded") is True

    # A form mid-edit shows no usage, so a send leaves it and its typing alone.
    page.goto(page.base_url + "/settings/household/")
    page.get_by_label("Household name").fill("Lake house")
    send_from_panel(page, "One more")
    expect(trial).to_have_text("1 plan and 12 messages left in your free trial.")
    expect(page.locator("[data-callie-banner]")).to_have_count(0)
    expect(page.get_by_label("Household name")).to_have_value("Lake house")


def test_a_whole_page_swap_checks_the_whole_page_for_edits(planned):
    """When the page's shape changed (an empty week got a plan), the refresh takes all of main,
    so a form mid-edit anywhere there gets the banner instead."""
    expect = sync_api.expect
    page = planned
    page.goto(page.base_url + "/planner/?date=2026-12-14")
    # Make this page's parts differ from the server's, and start an edit outside them.
    page.evaluate(
        """() => {
          document.querySelector('.meal-list[data-callie-refresh]').remove();
          document.getElementById('main').insertAdjacentHTML('afterbegin',
            '<form><input name="note" aria-label="Note" value=""></form>');
        }"""
    )
    page.get_by_label("Note").fill("half typed")
    page.get_by_label("Note").blur()
    changed(page, "plan")
    banner = page.locator("[data-callie-banner]")
    expect(banner).to_contain_text("Callie changed this plan while you were editing.")
    expect(page.get_by_label("Note")).to_have_value("half typed")

    banner.get_by_role("button", name="Refresh").click()
    expect(page.locator(".meal-list[data-callie-refresh]")).to_be_visible()
    expect(page.get_by_label("Note")).to_have_count(0)


def test_a_settings_edit_page_gets_the_banner_and_keeps_its_scripts(settled):
    """Settings edit pages bind their scripts to the form, so a turn never swaps it: the banner
    shows even when nothing is typed, and Refresh reloads the page."""
    expect = sync_api.expect
    page = settled
    page.goto(page.base_url + "/settings/household/")
    page.evaluate("window.notReloaded = true; document.querySelector('form').dataset.first = '1'")
    changed(page, "household")
    banner = page.locator("[data-callie-banner]")
    expect(banner).to_contain_text("Callie changed your settings while you were editing.")
    banner.get_by_role("button", name="Refresh").click()
    page.wait_for_function("window.notReloaded === undefined")
    expect(banner).to_have_count(0)

    # A turn lands on the untouched page; the form keeps working as before.
    page.evaluate("document.querySelector('form').dataset.first = '1'")
    changed(page, "household")
    expect(banner).to_be_visible()
    assert page.evaluate("document.querySelector('form').dataset.first") == "1"
    page.get_by_label("Household name").fill("Lake house")
    page.locator(".breadcrumbs").get_by_role("link", name="Settings").click()
    expect(page.get_by_role("dialog", name="Discard changes?")).to_be_visible()


@pytest.fixture
def eating(live_server):
    """A household with a week of rice dinners that has nutrition data, signed in."""
    from catalog.models import StorageRule
    from tests.test_nutrition import RICE, fdc, meal, plan
    from tests.test_recipes import ingredient, make_recipe

    user = onboarded()
    rule = StorageRule.objects.create(
        slug="cooked-grains", food_type="Cooked grains", fridge_days=4, freezer_days=60
    )
    cooked = ingredient("cooked-white-rice", **fdc(**RICE))
    rice = make_recipe("rice", rule, title="Rice", lines=[(cooked, "600")], yield_amount="4")[1]
    week = plan(user.household)
    meal(week, rice)
    for page in signed_in(live_server, user.household):
        page.add_dinner = lambda day: meal(week, rice, day=day)
        yield page


def test_nutrition_updates_and_tints_what_changed(eating):
    expect = sync_api.expect
    page = eating
    page.goto(page.base_url + "/nutrition/?week=2026-11-16")
    page.evaluate("window.notReloaded = true")
    tuesday = page.locator('[data-callie-item="day-2"]')
    expect(tuesday).to_be_visible()
    page.add_dinner(1)
    changed(page, "plan")
    expect(tuesday).to_have_class(re.compile(r"\bcallie-changed\b"))
    # Monday's dinner and the daily average are the same as before, so they stay plain.
    for item in ("day-1", "average"):
        expect(page.locator(f'[data-callie-item="{item}"]')).not_to_have_class(
            re.compile(r"\bcallie-changed\b")
        )
    assert page.evaluate("window.notReloaded") is True
