import importlib.util
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import RequestFactory
from django.urls import reverse
from django.views.defaults import server_error

from accounts.models import Household
from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account

ROOT = Path(settings.BASE_DIR)

NAV_TARGETS = [
    ("planning:planner", "planner", "Planner"),
    ("planning:shopping", "shopping", "Shopping"),
    ("catalog:recipes", "recipes", "Recipes"),
    ("rotation:rotation", "rotation", "Rotation"),
    ("planning:nutrition", "nutrition", "Nutrition"),
    ("accounts:settings", "settings", "Settings"),
]


@pytest.fixture
def user(db):
    return create_account(OnboardingAnswers(), "cook@example.com", "plum-kettle-49", name="Jo")


def load_build_tokens():
    spec = importlib.util.spec_from_file_location("build_tokens", ROOT / "scripts/build_tokens.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Tokens


def test_tokens_css_matches_design_tokens_json():
    css = (ROOT / "static/css/tokens.css").read_text()
    assert css == load_build_tokens().build(), "Run scripts/build_tokens.py"


def test_tokens_are_rem_with_light_and_dark_themes():
    css = (ROOT / "static/css/tokens.css").read_text()
    assert "--space-lg: 1rem;" in css
    assert "--text-body: 1.125rem;" in css
    assert "--button-height-lg: 3.875rem;" in css
    light, dark = css.split('[data-bs-theme="dark"]')
    assert '[data-bs-theme="light"]' in light
    assert "--background: #FFFCF7;" in light
    assert "--background: #121212;" in dark
    assert "px;" not in css.replace("9999px;", "").replace("1px;", "").replace("2.5px;", "")


def test_motion_tokens_and_reduced_motion():
    css = (ROOT / "static/css/tokens.css").read_text()
    for token in [
        "--motion-press-duration: 400ms;",
        "--motion-panel-duration: 200ms;",
        "--motion-enter-duration: 150ms;",
        "--motion-highlight-duration: 1200ms;",
        "--motion-spinner-duration: 800ms;",
        "--motion-easing-standard: cubic-bezier(0.2, 0, 0, 1);",
        "--motion-easing-exit: cubic-bezier(0.4, 0, 1, 1);",
    ]:
        assert token in css
    reduced = css.split("@media (prefers-reduced-motion: reduce)")[1]
    assert "--motion-press-scale: 1;" in reduced
    assert "--motion-panel-offset: 0;" in reduced
    assert "--motion-enter-duration: 0ms;" in reduced
    # The spinner stays, slowed.
    assert "--motion-spinner-duration: 1600ms;" in reduced


# Public pages


def test_landing_shows_signed_out_navbar(client, db):
    response = client.get(reverse("accounts:landing"))
    assert response.status_code == 200
    html = response.content.decode()
    assert 'data-bs-theme="light"' in html
    assert 'class="navbar-site"' in html
    assert 'class="sidebar"' not in html
    assert 'href="/join/"' in html and 'href="/login/"' in html
    assert "css/tokens.css" in html and "css/base.css" in html
    assert "htmx" in html and "x-csrftoken" in html
    assert 'class="site-footer"' in html


def test_about_is_public(client, db):
    response = client.get(reverse("accounts:about"))
    assert response.status_code == 200
    assert "How meal prep works" in response.content.decode()


def test_landing_sends_signed_in_users_to_the_planner(client, user):
    client.force_login(user)
    response = client.get(reverse("accounts:landing"))
    assert response.status_code == 302
    assert response.url == reverse("planning:planner")


def test_signed_out_pages_leave_the_theme_to_the_browser(client, db):
    html = client.get(reverse("accounts:about")).content.decode()
    assert '<html lang="en" data-bs-theme="light">' in html


def test_household_theme_sets_data_bs_theme(client, user):
    Household.objects.filter(owner=user).update(theme="dark")
    client.force_login(user)
    html = client.get(reverse("planning:planner")).content.decode()
    assert 'data-bs-theme="dark" data-theme-locked' in html


# Nav targets


@pytest.mark.parametrize(("name", "section", "title"), NAV_TARGETS)
def test_nav_target_needs_login(client, db, name, section, title):
    response = client.get(reverse(name))
    assert response.status_code == 302
    assert response.url.startswith(reverse("account_login"))


@pytest.mark.parametrize(("name", "section", "title"), NAV_TARGETS)
def test_nav_target_renders_with_sidebar(client, user, name, section, title):
    client.force_login(user)
    response = client.get(reverse(name))
    assert response.status_code == 200
    html = response.content.decode()
    assert re.search(rf"<h1[^>]*>{title}</h1>", html), title
    assert 'class="sidebar"' in html
    assert 'class="navbar-site"' not in html
    assert 'id="nav-menu"' in html
    assert 'action="/logout/"' in html
    # Sidebar and phone menu; Settings is only a row in the phone menu.
    assert html.count('aria-current="page"') == (1 if section == "settings" else 2)
    for target, _, _ in NAV_TARGETS:
        assert f'href="{reverse(target)}"' in html


def test_sidebar_lists_sections_in_order(client, user):
    client.force_login(user)
    html = client.get(reverse("planning:planner")).content.decode()
    rail = html.split('class="nav-links nav-links--rail"')[1].split("</ul>")[0]
    order = [rail.index(label) for label in ["Planner", "Shopping", "Recipes", "Rotation", "Nut"]]
    assert order == sorted(order)
    assert ">J</span>" in html.replace("\n", "")  # avatar initial


# Errors


def test_missing_page_uses_404_template(client, db):
    response = client.get("/no-such-page/")
    assert response.status_code == 404
    assert "404.html" in [template.name for template in response.templates]
    assert "find that page" in response.content.decode()


def test_500_template_renders_without_context():
    response = server_error(RequestFactory().get("/"))
    assert response.status_code == 500
    html = response.content.decode()
    assert "Something went wrong" in html
    assert reverse("planning:planner") in html


# Shared controls


@pytest.fixture
def components_html(client, db, settings):
    settings.DEBUG = True
    return client.get(reverse("accounts:components")).content.decode()


def test_components_page_is_debug_only(client, db):
    assert client.get(reverse("accounts:components")).status_code == 404


def test_buttons_share_geometry_classes(components_html):
    for variant in ["primary", "secondary", "ghost"]:
        for size in ["lg", "md", "sm", "xs"]:
            assert f'class="btn btn-{variant} btn-{size} "' in components_html
    assert 'class="btn btn-secondary btn-md btn-icon "' in components_html
    assert 'aria-label="Add"' in components_html
    assert 'aria-busy="true"' in components_html
    css = (ROOT / "static/css/base.css").read_text()
    variants = css.split(".btn-primary {")[1].split(".btn:hover")[0]
    assert "height" not in variants and "padding" not in variants


def test_input_has_label_and_error_slot(components_html):
    assert '<label class="form-label" for="id_household">Household name</label>' in components_html
    assert 'id="id_household_error" role="alert"></div>' in components_html
    assert 'aria-invalid="true"' in components_html
    assert "Enter a full email address" in components_html
    assert 'aria-describedby="id_servings_error id_servings_hint"' in components_html


def test_other_controls_render(components_html):
    assert 'aria-pressed="true"' in components_html  # selected chip
    assert 'class="selection-row__input" type="radio" name="cooking" value="quick" checked' in (
        components_html
    )
    assert 'class="form-check-input" type="checkbox" id="id_freeze"' in components_html
    assert '<select class="form-select"' in components_html
    assert 'class="banner banner--warning "' in components_html
    assert 'class="toast toast--success hide"' in components_html
    assert 'class="modal fade dialog "' in components_html
    assert 'class="offcanvas offcanvas-bottom sheet "' in components_html
    assert 'class="dropdown-item dropdown-item--danger "' in components_html


def test_focus_is_visible():
    css = (ROOT / "static/css/base.css").read_text()
    assert ":focus-visible {\n  outline: var(--focus-ring);" in css
