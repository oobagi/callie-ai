"""Equipment warnings (#222): compact shows one "!" (on the picture); full keeps its legend."""

import re

import pytest
from django.template import engines
from django_cotton.compiler_regex import CottonCompiler

from catalog.models import Equipment

BLENDER = Equipment(slug="blender", name="Blender")
SLOW_COOKER = Equipment(slug="slow-cooker", name="Slow cooker")


def render(items, compact):
    markup = CottonCompiler().process('<c-equipment-warning :items="items" :compact="compact" />')
    return engines["django"].from_string(markup).render({"items": items, "compact": compact})


def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html)).strip()


@pytest.mark.parametrize(
    "items,key",
    [([BLENDER], "Missing"), ([BLENDER, SLOW_COOKER], "Missing · 1 more")],
)
def test_compact_has_one_mark_and_a_plain_key(items, key):
    html = render(items, compact=True)
    assert html.count('class="equipment-mark"') == 1
    assert 'class="equipment-legend"' not in html
    shown = text(html.split('class="equipment-warning__missing" aria-hidden="true">')[1])
    assert shown.startswith(key)
    assert ("more" in shown) == (len(items) > 1)


def test_compact_keeps_the_accessible_names():
    html = render([BLENDER, SLOW_COOKER], compact=True)
    assert '<span class="visually-hidden"> (missing)</span>' in html
    assert '<span class="visually-hidden">Slow cooker (missing)</span>' in html


def test_full_keeps_the_legend_and_marks_every_picture():
    html = render([BLENDER, SLOW_COOKER], compact=False)
    assert html.count('class="equipment-legend" aria-hidden="true"') == 1
    assert html.count('class="equipment-mark"') == 3  # two pictures plus the legend
    assert "more" not in html
