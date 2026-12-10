"""Inter is self-hosted with a metric-matched fallback, so text never reflows when it loads."""

import re
from pathlib import Path

import pytest
from django.conf import settings

ROOT = Path(settings.BASE_DIR)
FONT = "fonts/inter-4.1-latin.woff2"
BASE_CSS = (ROOT / "static/css/base.css").read_text()


def font_faces() -> dict[str, list[str]]:
    faces: dict[str, list[str]] = {}
    for face in re.findall(r"@font-face\s*{([^}]*)}", BASE_CSS):
        family = re.search(r"font-family:\s*([^;]+);", face).group(1).strip('"')
        faces.setdefault(family, []).append(face)
    return faces


def test_font_file_and_license_ship_with_the_app():
    assert (ROOT / "static" / FONT).read_bytes()[:4] == b"wOF2"
    assert "SIL Open Font License" in (ROOT / "static/fonts/LICENSE-inter.txt").read_text()


def test_inter_face_is_local_optional_and_covers_the_token_weights():
    (face,) = font_faces()["Inter"]
    assert f'url("../{FONT}")' in face
    assert "font-weight: 400 800;" in face
    # optional, not swap: a late font never swaps in and reflows the page.
    assert re.search(r"font-display:\s*optional;", face)


def test_fallback_faces_are_metric_matched_for_regular_and_bold():
    regular, bold = font_faces()["Inter Fallback"]
    assert 'local("Arial")' in regular and "font-weight: 400 500;" in regular
    assert 'local("Arial Bold")' in bold and "font-weight: 600 800;" in bold
    descriptors = ("size-adjust", "ascent-override", "descent-override", "line-gap-override")
    for face in (regular, bold):
        for descriptor in descriptors:
            assert re.search(rf"{descriptor}:\s*[\d.]+%;", face), descriptor


def test_font_stack_puts_the_fallback_right_after_inter():
    tokens = (ROOT / "static/css/tokens.css").read_text()
    assert '--font-family: Inter, "Inter Fallback", ' in tokens


@pytest.mark.django_db
def test_every_page_preloads_the_font(client):
    html = client.get("/login/").content.decode()
    assert re.search(
        rf'<link rel="preload" href="[^"]*{re.escape(FONT)}" as="font" '
        r'type="font/woff2" crossorigin>',
        html,
    )


def test_no_font_cdn():
    sources = [*(ROOT / "templates").rglob("*.html"), *(ROOT / "static/css").rglob("*.css")]
    for path in sources:
        text = path.read_text()
        for host in ("fonts.googleapis.com", "fonts.gstatic.com", "rsms.me"):
            assert host not in text, f"{path.relative_to(ROOT)} loads a font from {host}"
