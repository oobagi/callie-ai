"""Shared controls: escaping, the bound `:field` option, and the error color's contrast."""

import json
import re
from pathlib import Path

import pytest
from django import forms
from django.conf import settings
from django.template import engines
from django.urls import reverse
from django_cotton.compiler_regex import CottonCompiler

from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account

ROOT = Path(settings.BASE_DIR)
ATTACK = '"x" onfocus="alert(1)"'


def render(markup: str, **context) -> str:
    template = engines["django"].from_string(CottonCompiler().process(markup))
    return template.render(context)


class DemoForm(forms.Form):
    email = forms.EmailField(label="Email", help_text="We never share it.")
    note = forms.CharField(label="Note", required=False, widget=forms.Textarea)
    units = forms.ChoiceField(label="Units", choices=[("us", "US"), ("metric", "Metric")])
    agree = forms.BooleanField(label="I agree")


# Escaping


def test_plain_attributes_and_vars_are_escaped():
    html = render(
        '<c-input name="q" label="{{ v }}" value="{{ v }}" hint="{{ v }}" placeholder="{{ v }}" />'
        '<c-button title="{{ v }}">{{ v }}</c-button>',
        v=ATTACK,
    )
    assert "onfocus=" not in html.replace("onfocus=&quot;", "")
    assert 'placeholder="&quot;x&quot; onfocus=&quot;alert(1)&quot;"' in html
    assert 'title="&quot;x&quot; onfocus=&quot;alert(1)&quot;"' in html


def test_bound_field_values_and_errors_are_escaped():
    form = DemoForm({"email": ATTACK, "note": "</textarea><script>x</script>"})
    html = render(
        '<c-input :field="form.email" /><c-input :field="form.note" multiline />', form=form
    )
    assert "<script>" not in html
    assert 'value="&quot;x&quot; onfocus=&quot;alert(1)&quot;"' in html


def test_every_component_with_attrs_warns_against_dynamic_user_text():
    for path in sorted((ROOT / "templates/cotton").glob("*.html")):
        text = path.read_text()
        if "{{ attrs }}" in text.split("{% endcomment %}")[-1]:
            assert "Never pass user text through a `:` attribute" in text, path.name


# Bound fields


def test_input_renders_a_bound_field():
    html = render('<c-input :field="form.email" />', form=DemoForm({"email": "cook@example"}))
    assert '<label class="form-label" for="id_email">Email</label>' in html
    assert 'name="email" value="cook@example"' in html
    assert 'class="form-control is-invalid"' in html
    assert 'aria-describedby="id_email_error id_email_hint" aria-invalid="true" required' in html
    assert '<div class="form-text" id="id_email_hint">We never share it.</div>' in html
    assert 'id="id_email_error" role="alert">Enter a valid email address.</div>' in html


def test_input_field_uses_the_form_prefix_and_plain_params_win():
    form = DemoForm({"demo-email": "a@b.co"}, prefix="demo")
    form.is_valid()
    html = render('<c-input :field="form.email" label="Your email" error="Taken." />', form=form)
    assert '<label class="form-label" for="id_demo-email">Your email</label>' in html
    assert 'name="demo-email" value="a@b.co"' in html
    assert 'role="alert">Taken.</div>' in html


def test_unbound_field_has_no_value_or_error():
    html = render('<c-input :field="form.email" />', form=DemoForm())
    assert "value=" not in html
    assert "is-invalid" not in html
    assert 'role="alert"></div>' in html


def test_password_input_never_echoes_the_value():
    html = render('<c-input :field="form.email" type="password" />', form=DemoForm({"email": "x"}))
    assert "value=" not in html


def test_textarea_renders_a_bound_field():
    html = render('<c-input :field="form.note" multiline />', form=DemoForm({"note": "Hi"}))
    assert "<textarea" in html
    assert ">Hi</textarea>" in html
    assert " required" not in html


def test_select_renders_bound_choices_with_the_value_selected():
    html = render('<c-select :field="form.units" />', form=DemoForm({"units": "metric"}))
    assert '<label class="form-label" for="id_units">Units</label>' in html
    assert '<option value="us">US</option>' in html
    assert '<option value="metric" selected>Metric</option>' in html
    assert 'aria-describedby="id_units_error"' in html


def test_select_keeps_slot_options_and_shows_field_errors():
    html = render(
        '<c-select :field="form.units"><option>Only</option></c-select>',
        form=DemoForm({"units": "nope"}),
    )
    assert "<option>Only</option>" in html
    assert "Metric" not in html
    assert 'aria-invalid="true"' in html
    assert "Select a valid choice." in html


def test_checkbox_renders_a_bound_field():
    html = render('<c-checkbox :field="form.agree" />', form=DemoForm({}))
    assert 'id="id_agree" name="agree"' in html
    assert " checked" not in html
    assert '<label class="form-check-label" for="id_agree">I agree</label>' in html
    assert 'aria-describedby="id_agree_error" aria-invalid="true" required' in html
    assert 'id="id_agree_error" role="alert">This field is required.</div>' in html
    checked = render('<c-checkbox :field="form.agree" />', form=DemoForm({"agree": "on"}))
    assert " checked" in checked


def test_checkbox_has_hint_and_error_slots():
    html = render(
        '<c-checkbox name="snacks" hint="Two a day." error="Pick one.">Snacks</c-checkbox>'
    )
    assert 'aria-describedby="id_snacks_error id_snacks_hint" aria-invalid="true"' in html
    assert '<div class="form-text" id="id_snacks_hint">Two a day.</div>' in html
    assert 'id="id_snacks_error" role="alert">Pick one.</div>' in html
    assert ">Snacks</label>" in html


def test_plain_controls_still_render_as_before():
    html = render(
        '<c-input name="household" label="Household name" />'
        '<c-select name="units" label="Units"><option>US</option></c-select>'
        '<c-checkbox name="freeze" checked>Freeze</c-checkbox>'
    )
    assert '<label class="form-label" for="id_household">Household name</label>' in html
    assert 'name="household" aria-describedby="id_household_error"' in html
    assert '<select class="form-select" id="id_units" name="units"' in html
    assert 'type="checkbox" id="id_freeze" name="freeze" value="on" checked' in html


# Tokens


def contrast(foreground: str, background: str) -> float:
    def luminance(hex_color: str) -> float:
        channels = [int(hex_color.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted([luminance(foreground), luminance(background)], reverse=True)
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_error_text_meets_aa_on_page_and_surface(theme):
    colors = json.loads((ROOT / "docs/design-tokens.json").read_text())["colors"][theme]
    for background in ["background", "surface"]:
        assert contrast(colors["error"], colors[background]) >= 4.5, background


def test_button_tokens_match_design_md():
    tokens = json.loads((ROOT / "docs/design-tokens.json").read_text())
    button = tokens["components"]["button"]
    assert button["heights"]["xs"] == 36
    assert set(button["textPaddingHorizontal"].values()) == {16}
    assert tokens["components"]["input"]["paddingHorizontal"] == 16
    assert tokens["layout"]["labelIndent"]["input"] == 16
    css = (ROOT / "static/css/tokens.css").read_text()
    assert "--button-height-xs: 2.25rem;" in css


# Shell


@pytest.fixture
def user(db):
    return create_account(OnboardingAnswers(), "cook@example.com", "plum-kettle-49", name="Jo")


def test_signed_in_404_has_a_desktop_h1(client, user):
    client.force_login(user)
    html = client.get("/no-such-page/").content.decode()
    assert '<h1 class="visually-hidden page-header--desktop">Not found</h1>' in html
    css = (ROOT / "static/css/base.css").read_text()
    assert ".app .page-header--desktop {\n    display: none;" in css


def test_sidebar_padding_only_when_the_sidebar_renders():
    css = (ROOT / "static/css/base.css").read_text()
    assert ".app:has(> .sidebar) {\n    padding-left: var(--sidebar-width);" in css
    assert not re.search(r"\.app \{\s*padding-left", css)


def test_toasts_are_announced_once(client, user):
    client.force_login(user)
    html = client.get(reverse("planning:planner")).content.decode()
    assert '<div class="toast-stack">' in html
    toast = render('<c-toast tone="error">Nope</c-toast>')
    assert 'role="alert" aria-atomic="true"' in toast
    assert "aria-live" not in toast


def test_account_menu_theme_item_saves_to_the_household(client, user):
    # #58 brought the theme item back: it posts to Settings, which saves it on the household.
    client.force_login(user)
    html = client.get(reverse("planning:planner")).content.decode()
    menu = html.split('class="menu dropup')[1].split("</ul>")[0]
    assert "data-theme-toggle" not in menu
    assert f'action="{reverse("accounts:settings_theme")}"' in menu
    assert "Dark mode" in menu
    assert "Settings" in menu


# Review round 1 on #116


class SignInForm(forms.Form):
    email = forms.EmailField(
        label="Email", widget=forms.EmailInput(attrs={"autocomplete": "email"})
    )
    password = forms.CharField(label="Password", widget=forms.PasswordInput)
    pin = forms.CharField(label="PIN", widget=forms.PasswordInput(render_value=True))
    servings = forms.IntegerField(label="Servings", min_value=0, max_value=12)
    name = forms.CharField(label="Name", min_length=2, max_length=40)
    diets = forms.MultipleChoiceField(
        label="Diets", choices=[("veg", "Vegetarian"), ("vegan", "Vegan"), ("gf", "Gluten-free")]
    )
    remember = forms.BooleanField(label="Remember me", required=False)


def failed_sign_in() -> SignInForm:
    form = SignInForm(
        {
            "email": "cook@example.com",
            "password": "hunter2",
            "pin": "1234",
            "servings": "0",
            "name": "J",
            "diets": ["veg", "gf"],
            "remember": "on",
        }
    )
    assert not form.is_valid()
    return form


def test_password_widget_sets_the_type_and_never_echoes_after_a_failed_submit():
    html = render('<c-input :field="form.password" />', form=failed_sign_in())
    assert 'type="password"' in html
    assert "hunter2" not in html
    assert "value=" not in html


def test_password_widget_with_render_value_keeps_it():
    html = render('<c-input :field="form.pin" />', form=failed_sign_in())
    assert 'type="password"' in html
    assert 'value="1234"' in html


def test_input_type_comes_from_the_widget_unless_passed():
    form = failed_sign_in()
    assert 'type="email"' in render('<c-input :field="form.email" />', form=form)
    assert 'type="number"' in render('<c-input :field="form.servings" />', form=form)
    assert 'type="text"' in render('<c-input :field="form.email" type="text" />', form=form)
    assert 'type="text"' in render('<c-input name="q" label="Search" />')


def test_widget_attrs_carry_over_and_caller_attrs_win():
    form = failed_sign_in()
    email = render('<c-input :field="form.email" />', form=form)
    assert 'maxlength="320"' in email
    assert 'autocomplete="email"' in email
    servings = render('<c-input :field="form.servings" />', form=form)
    assert 'min="0" max="12"' in servings
    assert 'value="0"' in servings
    name = render('<c-input :field="form.name" maxlength="10" required />', form=form)
    assert name.count("maxlength=") == 1
    assert 'maxlength="10"' in name
    assert 'minlength="2"' in name
    assert name.count("required") == 1


def test_multiple_choice_select_selects_every_value():
    html = render('<c-select :field="form.diets" />', form=failed_sign_in())
    assert 'name="diets" aria-describedby="id_diets_error" multiple required' in html
    assert '<option value="veg" selected>Vegetarian</option>' in html
    assert '<option value="vegan">Vegan</option>' in html
    assert '<option value="gf" selected>Gluten-free</option>' in html


def test_checked_false_overrides_the_bound_value():
    form = failed_sign_in()
    assert " checked" in render('<c-checkbox :field="form.remember" />', form=form)
    assert " checked" not in render(
        '<c-checkbox :field="form.remember" :checked="False" />', form=form
    )
    assert " checked" in render('<c-checkbox name="x" checked>X</c-checkbox>')
    assert " checked" not in render('<c-checkbox name="x">X</c-checkbox>')


# Penpot match (#40): shared tokens and components


def test_tokens_carry_the_penpot_divider_and_popup_shadows():
    css = (ROOT / "static/css/tokens.css").read_text()
    light = css.split('[data-bs-theme="light"] {')[1].split("}")[0]
    dark = css.split('[data-bs-theme="dark"] {')[1].split("}")[0]
    assert "--divider: #EEEAE4;" in light and "--divider: #2B2B2B;" in dark
    assert "--segment-divider:" in light and "--segment-divider:" in dark
    assert "--shadow-dialog: 0 0.5rem 2rem" in light and "--shadow-sheet: 0 -0.25rem 1.5rem" in dark
    assert "--sidebar-width: 5.5rem;" in css and "--page-gutter-app: 4.75rem;" in css
    base = (ROOT / "static/css/base.css").read_text()
    assert "--divider:" not in base and "--sidebar-width:" not in base


def test_search_field_escapes_the_query():
    html = render('<c-search-field name="q" value="{{ v }}" label="Search recipes" />', v=ATTACK)
    assert 'class="search-field__input" type="search" name="q"' in html
    assert 'value="&quot;x&quot; onfocus=&quot;alert(1)&quot;"' in html
    assert 'value="a&amp;b"' in render(
        '<c-search-field name="q" value="{{ v }}" label="S" />', v="a&b"
    )


def test_segmented_tabs_and_number_stepper_render():
    html = render(
        '<c-segmented-tabs label="View" compact>'
        '<c-segmented-tab name="view" value="today" checked>Today</c-segmented-tab>'
        '<c-segmented-tab name="view" value="calendar">Calendar</c-segmented-tab>'
        "</c-segmented-tabs>"
        '<c-number-stepper name="portion" value="1.5" label="Portion size" />'
    )
    assert 'class="segmented segmented--compact " role="radiogroup" aria-label="View"' in html
    assert 'type="radio" name="view" value="today" checked' in html
    assert 'class="stepper" data-stepper' in html and 'aria-label="Portion size"' in html


def test_toast_is_a_pill_with_an_optional_action():
    html = render(
        '<c-toast>Deleted rice<c-slot name="action"><c-button size="xs">Undo</c-button>'
        "</c-slot></c-toast>"
    )
    action = html.split('<div class="toast__action">')[1]
    assert 'class="btn btn-primary btn-xs' in action and "Undo" in action
    # Undo and error toasts can be closed early; a plain one just times out.
    assert 'class="toast__close"' in html and "toast__icon" not in html
    assert 'class="toast__close"' in render('<c-toast tone="error">Nope</c-toast>')
    assert "toast__close" not in render("<c-toast>Saved</c-toast>")


def test_password_field_toggle_and_error_summary(client, db):
    html = client.get(reverse("account_login")).content.decode()
    assert 'class="password-field__toggle"' in html and 'aria-label="Show password"' in html
    # The state is read from aria-pressed alone, so the label stays put.
    assert "Hide password" not in html
    # Both eyes are in the server HTML; CSS shows one from aria-pressed, so nothing swaps or moves.
    toggle = html.split('class="password-field__toggle"')[1].split("</button>")[0]
    assert 'lucide.svg#eye"' in toggle and "lucide.svg#eye-off" in toggle
    assert "password-field__show" in toggle and "password-field__hide" in toggle
    html = client.post(reverse("account_login"), {"login": "", "password": ""}).content.decode()
    assert 'class="form-error-summary"' in html and "alert-danger" not in html


def test_site_footer_and_account_menu_match_the_design(client, user):
    html = client.get(reverse("accounts:about")).content.decode()
    footer = html.split('<footer class="site-footer">')[1].split("</footer>")[0]
    assert "© 2026 Callie AI" in footer and "github.com/oobagi/callie-ai" in footer
    client.force_login(user)
    html = client.get(reverse("planning:planner")).content.decode()
    menu = html.split('class="menu dropup')[1].split("</ul>")[0]
    assert (
        'class="account-menu__header"' in menu
        and 'class="account-menu__divider" aria-hidden="true"' in menu
    )


def test_segmented_tabs_take_a_visible_label():
    html = render(
        '<c-segmented-tabs labelledby="diet-0" compact>'
        '<c-segmented-tab name="strict" value="must" checked="1">Must</c-segmented-tab>'
        '<c-segmented-tab name="strict" value="prefer" checked="">Prefer</c-segmented-tab>'
        "</c-segmented-tabs>"
    )
    assert 'aria-labelledby="diet-0"' in html and "aria-label=" not in html
    assert html.count(" checked") == 1


def test_top_bar_shows_a_subtitle_and_skips_empty_actions():
    html = render(
        '<c-top-bar><c-slot name="title">Sesame soba</c-slot>'
        '<c-slot name="subtitle">Serves 4</c-slot></c-top-bar>'
    )
    assert '<h1 class="top-bar__title">Sesame soba</h1>' in html
    assert '<p class="top-bar__subtitle">Serves 4</p>' in html
    assert "top-bar__actions" not in html


def test_ask_dock_picks_the_section_placeholder_and_escapes_overrides():
    html = render('<c-ask-dock section="shopping" />')
    assert 'placeholder="Ask Callie about your list..."' in html
    assert 'data-desktop-placeholder="Ask Callie to add or swap items..."' in html
    assert 'action="/callie/"' in html and 'name="q"' in html and 'aria-label="Send"' in html
    html = render('<c-ask-dock placeholder="{{ p }}" />', p='"><script>')
    assert "<script>" not in html and "&quot;&gt;&lt;script&gt;" in html


def test_signed_in_pages_get_the_dock_except_not_found_and_callie(client, user):
    client.force_login(user)
    recipes = client.get(reverse("catalog:recipes")).content.decode()
    assert 'class="ask-dock"' in recipes and "Ask Callie for a recipe..." in recipes
    assert 'class="ask-dock"' not in client.get("/no-such-page/").content.decode()
    callie = client.get(reverse("ai:callie"), {"q": "Make Tuesday vegetarian"})
    assert callie.status_code == 200 and 'class="ask-dock"' not in callie.content.decode()


def test_signed_out_pages_have_no_dock(client, db):
    assert 'class="ask-dock"' not in client.get("/").content.decode()


def test_script_states_are_set_before_first_paint():
    """theme.js runs in the head: it marks <html> with `js` (and `is-mac`), and CSS lays out the
    stepper buttons and the dock's key hint from those classes instead of moving them later."""
    theme = (ROOT / "static/js/theme.js").read_text()
    css = (ROOT / "static/css/base.css").read_text()
    assert 'root.classList.add("js")' in theme and 'root.classList.add("is-mac")' in theme
    # No script: the stepper's buttons hide, so only the typed field shows.
    assert "html:not(.js) .stepper [data-stepper-down]" in css
    assert "html:not(.js) .stepper [data-stepper-up]" in css
    assert "html:not(.js) .ask-dock__shortcut" in css
    html = render('<c-ask-dock section="recipes" />')
    assert '<span class="ask-dock__key-mac">⌘K</span>' in html
    assert '<span class="ask-dock__key-other">Ctrl K</span>' in html
