"""Accessibility pass (#40): axe and narrow-width checks on every page, light and dark.

Runs axe-core from a pinned CDN copy (no new package) against the live test server with the
sample plan loaded. Fails on any serious or critical axe violation and on any page that scrolls
sideways at 320 px. Skipped when Playwright's Chromium isn't installed or the CDN can't be
reached (`make setup` installs Chromium).
"""

import os
import urllib.request
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from django.utils import timezone

from tests.helpers import sample_plan

sync_api = pytest.importorskip("playwright.sync_api")

os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

AXE_URL = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"
WIDTHS = (320, 390, 1440)
THEMES = ("light", "dark")

SIGNED_OUT = ["/", "/about/", "/login/", "/join/", "/accounts/password/reset/", "/no-such-page/"]
ONBOARDING = ["/onboarding/"] + [
    f"/onboarding/{step}/"
    for step in (
        "household",
        "people",
        "goals",
        "meals",
        "diet",
        "allergens",
        "dislikes",
        "cuisines",
        "cooking",
        "repetition",
        "review",
        "account",
    )
]
SETTINGS_SECTIONS = (
    "household",
    "goals",
    "meals",
    "diet",
    "allergens",
    "dislikes",
    "cuisines",
    "equipment",
    "cook-days",
    "effort",
    "repetition",
)


def own_ingredient(sp):
    """A household copy of the rice: only a household's own ingredients have an edit page."""
    ingredient = sp.raw_rice
    ingredient.pk = None
    ingredient.owner = sp.household
    ingredient.slug = "household-white-rice"
    ingredient.save()
    return ingredient


def signed_in_pages(sp):
    recipe = sp.versions["chicken-rice-bowl"].recipe
    return [
        "/planner/",
        f"/planner/?date={sp.sunday.isoformat()}",
        "/planner/saved/",
        f"/plans/{sp.template.pk}/",
        f"/plans/dated/{sp.plan.pk}/",
        "/generate/",
        "/shopping/",
        "/prep/",
        "/nutrition/",
        "/rotation/",
        "/rotation/past/",
        "/recipes/",
        f"/recipes/{recipe.pk}/",
        f"/recipes/{recipe.pk}/edit/",
        "/recipes/new/",
        f"/ingredients/{own_ingredient(sp).pk}/edit/",
        "/settings/",
        "/settings/people/",
        "/settings/people/add/",
        f"/settings/people/{sp.members['jo'].pk}/",
        "/settings/email/sent/",
        "/planner/place/",
        f"/plans/{sp.template.pk}/place/",
        "/settings/email/",
        "/settings/password/",
        "/settings/plan/",
        "/settings/delete/",
        "/settings/agents/",
        *(f"/settings/{s}/" for s in SETTINGS_SECTIONS),
    ]


def _chromium_installed() -> bool:
    try:
        with sync_api.sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:
        return False


def _axe_source() -> str | None:
    try:
        with urllib.request.urlopen(AXE_URL, timeout=10) as response:
            return response.read().decode()
    except Exception:
        return None


pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(not _chromium_installed(), reason="Playwright Chromium isn't installed"),
]

# Sideways scroll at 320 px: the page is wider than the window.
OVERFLOW_JS = "document.documentElement.scrollWidth - document.documentElement.clientWidth"

# Controls a phone user can't reach: visible but past the edge of the window.
OFFSCREEN_JS = """
() => {
  // Chip rows scroll sideways on purpose; their chips are reachable by swipe and Tab.
  const inScroller = el => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      if (['auto', 'scroll'].includes(getComputedStyle(p).overflowX)) return true;
    }
    return false;
  };
  return [...document.querySelectorAll('a, button, input, select, textarea, [role=button]')]
  .filter(el => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden'
      && !el.closest('[hidden], .d-none, .visually-hidden, .offcanvas:not(.show),'
        + ' .modal:not(.show), .dropdown-menu:not(.show)')
      && (r.right > window.innerWidth + 1 || r.left < -1)
      && !inScroller(el);
  })
  .map(el => (el.getAttribute('aria-label') || el.textContent || el.name || el.tagName)
    .trim().slice(0, 40));
}
"""

# One Tab press: the newly focused control must show a focus style (its own or a wrapper's)
# and must not sit under a sticky footer, dock or top bar.
TAB_JS = """
() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const name = (el.getAttribute('aria-label') || el.textContent || el.name || el.id || el.tagName)
    .trim().replace(/\\s+/g, ' ').slice(0, 30);
  const r = el.getBoundingClientRect();
  if (r.width === 0 && r.height === 0) return null;
  let shown = false;
  for (let n = el, i = 0; n && i < 5; n = n.parentElement, i++) {
    const s = getComputedStyle(n);
    if ((s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== 'none') {
      shown = true;
      break;
    }
  }
  const x = Math.min(Math.max(r.left + r.width / 2, 0), innerWidth - 1);
  const y = Math.min(Math.max(r.top + r.height / 2, 0), innerHeight - 1);
  const hit = document.elementFromPoint(x, y);
  const label = el.labels && el.labels[0];
  const covered = hit && !(hit === el || el.contains(hit) || hit.contains(el)
    || (label && (label === hit || label.contains(hit))));
  const cover = covered ? (hit.className || hit.tagName).toString().slice(0, 40) : '';
  return {name, shown, covered: cover};
}
"""
MAX_TABS = 60
AXE_OPTIONS = "{resultTypes: ['violations']}"

# Every menu, sheet and dialog the page can open: open it, scan just the popup, close it.
TRIGGERS_JS = """
() => {
  const seen = new Set();
  return [...document.querySelectorAll('[data-bs-toggle=modal], [data-bs-toggle=offcanvas],'
      + ' [data-bs-toggle=dropdown]')]
    .filter(el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden')
    .map((el, i) => {
      el.dataset.a11yTrigger = i;
      const key = el.dataset.bsTarget || el.getAttribute('href') || el.textContent.trim();
      if (seen.has(key)) return null;
      seen.add(key);
      return String(i);
    })
    .filter(Boolean)
    .slice(0, 8);
}
"""
OPEN_POPUP = ".modal.show, .offcanvas.show, .dropdown-menu.show"
POPUP_AXE_JS = """
async () => {
  const open = document.querySelector('%s');
  if (!open) return null;
  const r = await axe.run(open, %s);
  return r.violations.filter(v => v.impact === 'serious' || v.impact === 'critical')
    .map(v => v.id + ': ' + v.nodes.slice(0, 2).map(n => n.target.join(' ')).join(' | '));
}
"""


def _popups(page):
    problems = []
    for index in page.evaluate(TRIGGERS_JS):
        trigger = page.locator(f'[data-a11y-trigger="{index}"]')
        try:
            trigger.click(timeout=2000)
            page.wait_for_selector(OPEN_POPUP, timeout=2000)
        except Exception:
            continue
        page.wait_for_timeout(400)
        name = trigger.get_attribute("aria-label") or trigger.inner_text().strip()[:30]
        found = page.evaluate(POPUP_AXE_JS % (OPEN_POPUP, AXE_OPTIONS)) or []
        problems += [f"popup '{name}' axe {v}" for v in found]
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        if page.locator(OPEN_POPUP).count():
            problems.append(f"popup '{name}' doesn't close with Escape")
            page.reload()
            page.wait_for_load_state("networkidle")
    return problems


def _tab_walk(page):
    """Problems found tabbing through the page from the top."""
    problems, seen = [], set()
    for _ in range(MAX_TABS):
        page.keyboard.press("Tab")
        found = page.evaluate(TAB_JS)
        if not found:
            continue
        key = found["name"]
        if key in seen:
            continue
        seen.add(key)
        if not found["shown"]:
            problems.append(f"no focus style on '{key}'")
        if found["covered"]:
            problems.append(f"'{key}' is under {found['covered']} when focused")
    return problems


def _session_cookie(user, url):
    session = SessionStore()
    session[SESSION_KEY] = str(user.pk)
    session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session.save()
    return {"name": settings.SESSION_COOKIE_NAME, "value": session.session_key, "url": url}


def _audit(browser, base, paths, theme, set_theme, cookie=None):
    """Return a list of problems for each path at each width in one theme."""
    problems = []
    for width in WIDTHS:
        context = browser.new_context(
            viewport={"width": width, "height": 800},
            bypass_csp=True,
            color_scheme=theme,
            reduced_motion="reduce",
        )
        if cookie:
            context.add_cookies([cookie])
        page = context.new_page()
        for path in paths:
            page.goto(base + path)
            page.wait_for_load_state("networkidle")
            if not set_theme:
                page.evaluate(f"document.documentElement.setAttribute('data-bs-theme', '{theme}')")
            page.evaluate(AXE)
            result = page.evaluate(
                """async () => {
                  const r = await axe.run(document, {resultTypes: ['violations']});
                  return r.violations
                    .filter(v => v.impact === 'serious' || v.impact === 'critical')
                    .map(v => v.id + ': ' + v.nodes.slice(0, 3).map(n => {
                      const d = (n.any[0] || {}).data || {};
                      const pair = d.contrastRatio
                        ? ` (${d.fgColor} on ${d.bgColor}, ${d.contrastRatio})` : '';
                      return n.target.join(' ') + pair;
                    }).join(' | '));
                }"""
            )
            where = f"{path} {width} {theme}"
            problems += [f"{where} axe {v}" for v in result]
            if width in (390, 1440):
                problems += [f"{where} {p}" for p in _tab_walk(page)]
                problems += [f"{where} {p}" for p in _popups(page)]
            if width == 320:
                overflow = page.evaluate(OVERFLOW_JS)
                if overflow > 0:
                    problems.append(f"{where} scrolls sideways by {overflow}px")
                offscreen = page.evaluate(OFFSCREEN_JS)
                if offscreen:
                    problems.append(f"{where} controls off screen: {offscreen}")
        context.close()
    if report := os.environ.get("A11Y_REPORT"):
        with open(report, "a") as f:
            f.write("".join(p + "\n" for p in problems))
    return problems


AXE = None


@pytest.fixture(scope="module")
def axe_source():
    source = _axe_source()
    if source is None:
        pytest.skip("axe-core CDN copy isn't reachable")
    return source


@pytest.fixture
def browser(axe_source):
    global AXE
    AXE = axe_source
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


def _long_labels(sp):
    """Stretch the names people type, so the narrow checks also cover long labels."""
    long_name = "Grandma Josephine's extra crunchy sheet pan chicken with roasted root vegetables"
    sp.template.__class__.objects.filter(pk=sp.template.pk).update(name=f"{long_name} week")
    sp.plan.__class__.objects.filter(pk=sp.plan.pk).update(name=f"{long_name} week")
    version = sp.versions["chicken-rice-bowl"]
    with connection.cursor() as cursor:  # versions are immutable through the ORM
        table = version._meta.db_table
        cursor.execute(f"UPDATE {table} SET title = %s WHERE id = %s", [long_name, version.pk])
    member = sp.members["jo"]
    member.__class__.objects.filter(pk=member.pk).update(name="Josephine Alexandria-Montgomery")


@pytest.mark.parametrize("theme", THEMES)
def test_signed_in_pages(live_server, browser, theme):
    sp = sample_plan()
    household = sp.household
    household.theme = theme
    household.onboarding_completed_at = timezone.now()
    household.save()
    _long_labels(sp)
    cookie = _session_cookie(household.owner, live_server.url)
    problems = _audit(browser, live_server.url, signed_in_pages(sp), theme, True, cookie)
    assert problems == [], "\n".join(problems)


@pytest.mark.parametrize("theme", THEMES)
def test_signed_out_pages(live_server, browser, theme):
    problems = _audit(browser, live_server.url, SIGNED_OUT + ONBOARDING, theme, False)
    assert problems == [], "\n".join(problems)


def test_reduced_motion(live_server, browser):
    """With reduced motion, presses and panels don't move; spinners keep turning, slower."""
    context = browser.new_context(reduced_motion="reduce")
    page = context.new_page()
    page.goto(live_server.url + "/login/")
    motion = page.evaluate(
        """() => {
          const root = getComputedStyle(document.documentElement);
          const button = getComputedStyle(document.querySelector('.btn'));
          return {
            panel: root.getPropertyValue('--motion-panel-duration').trim(),
            enter: root.getPropertyValue('--motion-enter-duration').trim(),
            button: button.transitionDuration,
          };
        }"""
    )
    context.close()
    assert motion == {"panel": "0ms", "enter": "0ms", "button": "0s, 0s"}


@pytest.mark.parametrize("theme", THEMES)
def test_callie_panel(live_server, browser, theme):
    """The Callie panel opens from the keyboard, takes focus, passes axe, and closes on Escape."""
    sp = sample_plan()
    sp.household.theme = theme
    sp.household.onboarding_completed_at = timezone.now()
    sp.household.save()
    cookie = _session_cookie(sp.household.owner, live_server.url)
    problems = []
    for width in (390, 1440):
        context = browser.new_context(
            viewport={"width": width, "height": 800}, bypass_csp=True, reduced_motion="reduce"
        )
        context.add_cookies([cookie])
        page = context.new_page()
        page.goto(live_server.url + "/planner/")
        page.wait_for_load_state("networkidle")
        page.keyboard.press("ControlOrMeta+k")
        page.wait_for_selector("#callie", state="visible")
        page.wait_for_timeout(300)
        if not page.evaluate("document.querySelector('#callie').contains(document.activeElement)"):
            problems.append(f"{width} focus stays outside the panel")
        page.evaluate(AXE)
        found = page.evaluate(POPUP_AXE_JS % ("#callie", AXE_OPTIONS)) or []
        problems += [f"{width} axe {v}" for v in found]
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        if page.locator("#callie").is_visible():
            problems.append(f"{width} panel doesn't close with Escape")
        context.close()
    assert problems == [], "\n".join(problems)
