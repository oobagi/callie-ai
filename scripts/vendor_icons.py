"""Add Lucide icons to the vendored sprite that <c-icon> draws from.

    .venv/bin/python scripts/vendor_icons.py calendar-clock chef-hat
    .venv/bin/python scripts/vendor_icons.py --from ~/Downloads/lucide/icons calendar-clock

Each name is a Lucide icon (https://lucide.dev/icons). The SVG comes from the pinned Lucide
release on GitHub, or from a local folder of Lucide SVGs with --from. Only the shapes go into
static/icons/lucide.svg as a <symbol>; <c-icon> sets the stroke. --check (also run by
tests/test_icons.py) confirms the sprite is sorted and well formed. No npm and no CDN at runtime.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

LUCIDE_VERSION = "1.80.0"
SOURCE = f"https://raw.githubusercontent.com/lucide-icons/lucide/{LUCIDE_VERSION}/icons/{{}}.svg"
SPRITE = Path(__file__).resolve().parent.parent / "static" / "icons" / "lucide.svg"
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SVG_NS = "http://www.w3.org/2000/svg"
HEADER = (
    f"<!-- Lucide {LUCIDE_VERSION} (ISC; see LICENSE-lucide.txt). "
    "Built by scripts/vendor_icons.py; add icons with it, don't edit by hand. -->"
)


def read_sprite() -> dict[str, str]:
    """Symbol id to its inner markup."""
    if not SPRITE.exists():
        return {}
    text = SPRITE.read_text()
    return {
        match.group(1): match.group(2).strip()
        for match in re.finditer(
            r'<symbol id="([^"]+)" viewBox="0 0 24 24">(.*?)</symbol>', text, re.S
        )
    }


def shapes(svg: str) -> str:
    """The drawing elements of one Lucide SVG, one per line, without the outer <svg>."""
    root = ElementTree.fromstring(svg)
    if root.tag != f"{{{SVG_NS}}}svg" or root.get("viewBox") != "0 0 24 24":
        raise ValueError("not a 24 x 24 Lucide SVG")
    parts = []
    for child in root:
        tag = child.tag.removeprefix(f"{{{SVG_NS}}}")
        if tag not in {"path", "circle", "rect", "line", "polyline", "polygon", "ellipse"}:
            raise ValueError(f"unexpected <{tag}>")
        attrs = " ".join(f'{key}="{value}"' for key, value in child.attrib.items())
        parts.append(f"<{tag} {attrs}/>")
    return "".join(parts)


def fetch(name: str, local: Path | None) -> str:
    if local:
        return (local / f"{name}.svg").read_text()
    with urllib.request.urlopen(SOURCE.format(name), timeout=20) as response:  # noqa: S310
        return response.read().decode()


def build(symbols: dict[str, str]) -> str:
    lines = [HEADER, f'<svg xmlns="{SVG_NS}">']
    for name in sorted(symbols):
        lines.append(f'<symbol id="{name}" viewBox="0 0 24 24">{symbols[name]}</symbol>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def write_sprite(symbols: dict[str, str]) -> None:
    SPRITE.parent.mkdir(parents=True, exist_ok=True)
    SPRITE.write_text(build(symbols))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="Lucide icon names to add")
    parser.add_argument("--from", dest="local", type=Path, help="folder of Lucide SVGs")
    parser.add_argument("--check", action="store_true", help="fail if the sprite needs a rebuild")
    args = parser.parse_args()

    symbols = read_sprite()
    if args.check:
        if SPRITE.read_text() != build(symbols):
            print("static/icons/lucide.svg is out of order; run scripts/vendor_icons.py")
            return 1
        return 0

    for name in args.names:
        if not NAME.match(name):
            parser.error(f"{name!r} is not a Lucide icon name")
        symbols[name] = shapes(fetch(name, args.local))
    write_sprite(symbols)
    print(f"{len(symbols)} icons in {SPRITE.relative_to(SPRITE.parent.parent.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
