"""Shared content components: Callie Prompt, Section Header, Settings Row, Status Pill, Recipe
Thumbnail, and Empty State."""

import re
from pathlib import Path

from django.conf import settings
from django.template import engines
from django_cotton.compiler_regex import CottonCompiler

ATTACK = '"><script>x</script>'


def render(markup: str, **context) -> str:
    return engines["django"].from_string(CottonCompiler().process(markup)).render(context).strip()


def squash(html: str) -> str:
    return " ".join(html.split())


def test_callie_prompt_levels_and_escaping():
    html = render('<c-callie-prompt title="{{ v }}" level="2">{{ v }}</c-callie-prompt>', v=ATTACK)
    assert '<h2 class="callie-prompt__title">' in html and "<script>" not in html
    assert 'class="callie-prompt__body"' in html
    assert "callie-prompt__body" not in render('<c-callie-prompt title="Hi" />')


def test_section_header_summary_and_action():
    html = squash(
        render(
            '<c-section-header title="{{ v }}" id="eq" summary="You have all 3">'
            '<a href="/x">See all</a></c-section-header>',
            v=ATTACK,
        )
    )
    assert '<h2 class="section-header__title" id="eq">&quot;&gt;&lt;script&gt;' in html
    assert '<p class="section-header__summary">You have all 3</p>' in html
    assert '<div class="section-header__action"><a href="/x">See all</a></div>' in html
    plain = render('<c-section-header title="Steps" />')
    assert "section-header__summary" not in plain and "section-header__action" not in plain


def test_settings_row_link_warning_and_plain():
    html = squash(
        render(
            '<c-settings-row layout="stacked" label="Allergens" value="{{ v }}" href="/a/"'
            ' warning="Check it" />',
            v=ATTACK,
        )
    )
    assert html.startswith('<a href="/a/" class="settings-row settings-row--stacked ')
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "settings-row__warning" in html and "lucide.svg#chevron-right" in html
    assert "Edit allergens" in html
    plain = squash(render('<c-settings-row label="Ava" value="Peanuts" />'))
    assert plain.startswith('<div class="settings-row settings-row--inline ')
    assert "chevron" not in plain and "settings-row__warning" not in plain


def test_settings_row_puts_each_warning_on_its_own_line():
    html = render(
        '<c-settings-row layout="stacked" label="Allergens" value="Peanuts" :warnings="w" />',
        w=['Confirm what "x" covers', ATTACK],
    )
    assert html.count('class="settings-row__warning"') == 2
    assert "Confirm what &quot;x&quot; covers" in html and "<script>" not in html


def test_every_cotton_tag_in_templates_has_a_component():
    """A renamed or deleted component fails here instead of at runtime on the page that uses it."""
    root = Path(settings.BASE_DIR) / "templates"
    cotton = root / "cotton"
    missing = []
    for path in root.rglob("*.html"):
        for name in set(re.findall(r"<c-([a-z0-9_.-]+)", path.read_text())):
            if name in ("vars", "slot"):
                continue
            base = cotton.joinpath(*name.replace("-", "_").split("."))
            if not (base.with_suffix(".html").exists() or (base / "index.html").exists()):
                missing.append(f"{path.relative_to(root)}: <c-{name}>")
    assert not missing, missing


def test_status_pill_tones_and_list_item():
    assert 'class="status-pill status-pill--gray ' in render("<c-status-pill>Saved</c-status-pill>")
    html = render(
        '<c-status-pill as="li" tone="red" icon="triangle-exclamation-point">Clash</c-status-pill>'
    )
    assert (
        html.startswith('<li class="status-pill status-pill--red ')
        and "lucide.svg#triangle" in html
    )


def test_recipe_thumb_photo_or_fallback():
    html = render('<c-recipe-thumb src="/p.jpg" size="sm" />')
    assert 'class="recipe-thumb recipe-thumb--sm ' in html and 'src="/p.jpg"' in html
    assert "lucide.svg" not in html
    assert "lucide.svg#layers" in render('<c-recipe-thumb kind="component" />')
    assert "lucide.svg#egg-fried" in render("<c-recipe-thumb />")

    class Recipe:
        kind = "snack"

    class Version:
        recipe = Recipe()

    html = render('<c-recipe-thumb :version="v" size="tile" />', v=Version())
    assert "recipe-thumb--tile recipe-thumb--snack" in html and "lucide.svg#coffee" in html


def test_empty_state_actions_only_when_given():
    html = squash(
        render(
            '<c-empty-state icon="search" title="{{ v }}">Try again.'
            '<c-slot name="actions"><a href="/">Home</a></c-slot></c-empty-state>',
            v=ATTACK,
        )
    )
    assert '<h2 class="state__title">&quot;&gt;&lt;script&gt;' in html
    assert '<p class="state__body">Try again.</p>' in html
    assert '<div class="state__actions"><a href="/">Home</a></div>' in html
    bare = render('<c-empty-state icon="hammer" title="Soon" level="1" />')
    assert "<h1 " in bare and "state__actions" not in bare and "state__body" not in bare


def test_empty_state_title_can_be_a_slot():
    html = render(
        '<c-empty-state><c-slot name="title">No match for {{ q }}</c-slot>'
        "Try another word.</c-empty-state>",
        q=ATTACK,
    )
    assert "No match for &quot;&gt;&lt;script&gt;" in html and "<script>" not in html
    assert "lucide.svg#inbox" in html  # the default icon, as in #148


def test_empty_state_skeleton_only_when_asked():
    html = render(
        '<c-empty-state icon="search" title="Nothing" skeleton="cards" class="state--page" />'
    )
    assert 'class="state-skeleton state-skeleton--cards"' in html
    assert 'class="state-skeleton__ghost" aria-hidden="true"' in html
    assert 'class="state state--page"' in html
    assert "state-skeleton" not in render('<c-empty-state icon="search" title="Nothing" />')
