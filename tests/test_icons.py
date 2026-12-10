"""Icons: every icon is a Lucide symbol from the vendored sprite, drawn by <c-icon>."""

import importlib.util
import re
from pathlib import Path

from django.conf import settings
from django.template import engines
from django_cotton.compiler_regex import CottonCompiler

from accounts import forms as account_forms
from catalog import views as catalog_views

ROOT = Path(settings.BASE_DIR)
TEMPLATES = sorted((ROOT / "templates").rglob("*.html"))


def render(markup: str, **context) -> str:
    return engines["django"].from_string(CottonCompiler().process(markup)).render(context)


def load_vendor():
    spec = importlib.util.spec_from_file_location("vendor_icons", ROOT / "scripts/vendor_icons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sprite_names() -> set[str]:
    return set(load_vendor().read_sprite())


def test_no_bootstrap_icons_left():
    pattern = re.compile(r'bi bi-|class="bi[ "]|bootstrap-icons')
    hits = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in [*TEMPLATES, *sorted((ROOT / "static/js").rglob("*.js"))]
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert not hits, "Use <c-icon name=...> (map in templates/cotton/icon.html): " + ", ".join(hits)


def test_sprite_is_built_by_the_script():
    vendor = load_vendor()
    assert vendor.SPRITE.read_text() == vendor.build(vendor.read_sprite()), (
        "Run scripts/vendor_icons.py"
    )
    assert (vendor.SPRITE.parent / "LICENSE-lucide.txt").exists()


def test_every_icon_name_is_in_the_sprite():
    names = sprite_names()
    used = set()
    for path in TEMPLATES:
        text = path.read_text()
        # name= on <c-icon> and icon= on components; a value can branch with {% if %}
        values = re.findall(r'<c-icon\b[^>]*?\bname="([^"]*)"', text)
        values += re.findall(r'\bicon="([^"]*)"', text)
        for value in values:
            used.update(re.sub(r"\{%.*?%\}|\{\{.*?\}\}", " ", value).split())
    for choices in (
        account_forms.GOAL_CHOICES,
        account_forms.MEAL_CHOICES,
        account_forms.REPEAT_CHOICES,
    ):
        used.update(choice[-1] for choice in choices)
    used.update(icon for _, _, icon in catalog_views.FILTERS)
    missing = sorted(used - names)
    assert not missing, f"Add with scripts/vendor_icons.py: {missing}"


def test_icon_renders_inline_svg_with_fixed_size():
    html = render('<c-icon name="heart" />')
    assert html.startswith('<svg class="icon" ')
    assert 'width="1em" height="1em"' in html and 'aria-hidden="true"' in html
    assert "/static/icons/lucide.svg#heart" in html and "icon--filled" not in html


def test_icon_label_and_filled():
    html = render('<c-icon name="heart" label="{{ v }}" filled="1" />', v='"><script>')
    assert 'role="img"' in html and "aria-hidden" not in html
    assert 'aria-label="&quot;&gt;&lt;script&gt;"' in html
    assert "icon--filled" in html


def test_button_draws_its_icon_with_c_icon():
    html = render('<c-button icon="plus" label="Add" />')
    assert "lucide.svg#plus" in html and "<i " not in html
