"""One page header and width system across the five sections (#192)."""

import re
from pathlib import Path

import pytest
from django.conf import settings

from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account

ROOT = Path(settings.BASE_DIR)
SECTIONS = {
    "/planner/": "Planner",
    "/shopping/": "Shopping",
    "/recipes/": "Recipes",
    "/rotation/": "Rotation",
    "/nutrition/": "Nutrition",
}


@pytest.fixture
def user(db):
    return create_account(OnboardingAnswers(), "cook@example.com", "plum-kettle-49", name="Jo")


@pytest.mark.parametrize("path,title", SECTIONS.items())
def test_each_section_uses_the_shared_page_header(client, user, path, title):
    client.force_login(user)
    html = client.get(path).content.decode()
    assert html.count('class="page-header__title"') == 1
    assert f'<h1 class="page-header__title">{title}</h1>' in html
    # The phone top bar names the same section on every visit ("Shopping", not "Shopping list").
    if path != "/planner/":
        assert f'<h1 class="top-bar__title">{title}</h1>' in html


def test_shopping_keeps_its_tabs_on_phones_only_when_there_are_tabs(client, user):
    client.force_login(user)
    html = client.get("/shopping/").content.decode()
    header = re.search(r'<header class="page-header[^"]*', html).group(0)
    assert "page-header--desktop" in header  # no cook days, so no tabs to keep


def test_no_page_overrides_the_title_spot_or_width():
    pages = ROOT / "static/css/pages"
    for name in ("planner", "shopping", "recipes", "rotation", "nutrition"):
        css = (pages / f"{name}.css").read_text()
        assert "--page-width-narrow:" not in css, name
        assert ".page-header__summary" not in css, name
        assert not re.search(r"-page\s*\{[^}]*max-width", css), name


def test_narrow_pages_share_the_wide_frame_next_to_the_sidebar():
    css = (ROOT / "static/css/base.css").read_text()
    assert (
        ".app:has(> .sidebar) .page--narrow {\n"
        "    max-width: calc(var(--page-width-wide) + 2 * var(--space-xl));"
    ) in css
    assert (
        ":where(.app:has(> .sidebar) .page--narrow) > * {\n    max-width: var(--page-width-narrow);"
    ) in css
