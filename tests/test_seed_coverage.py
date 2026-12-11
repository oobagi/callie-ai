"""Starter collection coverage (#25, #26): counts, storage, allergens, equipment, reuse.

Run `python tests/test_seed_coverage.py` to print the report.
"""

from collections import Counter
from functools import cache
from pathlib import Path

import yaml

SEED = Path(__file__).resolve().parent.parent / "seed"
ALLERGENS = (
    "milk",
    "egg",
    "peanut",
    "tree-nut",
    "soy",
    "wheat",
    "fish",
    "crustacean-shellfish",
    "sesame",
)
NON_BASIC = {
    "rice-cooker",
    "electric-pressure-cooker",
    "slow-cooker",
    "food-processor",
    "blender",
    "air-fryer",
}


def _load(name: str, key: str) -> dict[str, dict]:
    return {r["slug"]: r for r in yaml.safe_load((SEED / name).read_text())[key]}


INGREDIENTS = _load("ingredients.yaml", "ingredients")
RULES = _load("storage_rules.yaml", "storage_rules")
RECIPES = {
    r["slug"]: r for r in (yaml.safe_load(p.read_text()) for p in SEED.glob("recipes/*.yaml"))
}


def _kind(kind: str) -> list[dict]:
    return [r for r in RECIPES.values() if r["kind"] == kind]


@cache
def flat_ingredients(slug: str) -> frozenset[str]:
    recipe = RECIPES[slug]
    found = {line["ingredient"] for line in recipe["ingredients"]}
    for line in recipe["components"]:
        found |= flat_ingredients(line["recipe"])
    return frozenset(found)


def allergens(slug: str) -> set[str]:
    return {t for i in flat_ingredients(slug) for t in INGREDIENTS[i]["exclusion_tags"]}


def report() -> dict:
    dishes = _kind("dish")
    reuse = Counter(line["recipe"] for d in dishes for line in d["components"])
    return {
        "counts": {k: len(_kind(k)) for k in ("component", "snack", "dish")},
        "no_freeze": sorted(
            s for s, r in RECIPES.items() if RULES[r["storage_rule"]]["freezer_days"] is None
        ),
        "fridge_3_or_less": sorted(
            s for s, r in RECIPES.items() if RULES[r["storage_rule"]]["fridge_days"] <= 3
        ),
        "allergen_free_dishes": {
            a: sum(a not in allergens(d["slug"]) for d in dishes) for a in ALLERGENS
        },
        "non_basic": sorted(s for s, r in RECIPES.items() if NON_BASIC & set(r["equipment"])),
        "component_reuse": {c["slug"]: reuse[c["slug"]] for c in _kind("component")},
        "dishes_with_components": sum(bool(d["components"]) for d in dishes),
        "cuisines": Counter(c for r in RECIPES.values() for c in r["tags"]["cuisine"]),
    }


def test_counts():
    assert report()["counts"] == {"component": 12, "snack": 12, "dish": 24}


def test_storage_scenario_8():
    r = report()
    assert len(r["no_freeze"]) >= 4
    assert len(r["fridge_3_or_less"]) >= 4


def test_allergen_free_dishes_scenario_3():
    for allergen, free in report()["allergen_free_dishes"].items():
        assert free >= 8, allergen


def test_non_basic_equipment():
    assert len(report()["non_basic"]) >= 6


def test_dishes_reuse_every_component():
    r = report()
    assert all(r["component_reuse"].values()), r["component_reuse"]
    assert r["dishes_with_components"] >= 12


def test_component_yields_are_measured():
    for c in _kind("component"):
        assert c["yield"]["unit"] in ("g", "mL", "count")
        assert c["serving_amount"]["unit"] == c["yield"]["unit"]


def test_every_equipment_slug_has_its_own_catalog_png():
    from struct import unpack

    from django.contrib.staticfiles import finders

    from catalog.templatetags.recipes import equipment_image

    for slug in _load("equipment.yaml", "equipment"):
        path = equipment_image(slug)
        assert path and Path(path).stem == slug, slug
        data = Path(finders.find(path)).read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n"), slug
        # PNG IHDR dimensions, bit depth, and color type (6 is RGBA).
        assert unpack(">IIBB", data[16:26]) == (144, 144, 8, 6), slug


if __name__ == "__main__":
    r = report()
    print("counts:", r["counts"])
    print(f"no freezer days ({len(r['no_freeze'])}):", ", ".join(r["no_freeze"]))
    print(f"fridge life <= 3 days: {len(r['fridge_3_or_less'])} recipes")
    print("dishes free of each allergen after flattening (of 24):")
    for a, n in r["allergen_free_dishes"].items():
        print(f"  {a}: {n}")
    print(f"non-basic equipment ({len(r['non_basic'])}):", ", ".join(r["non_basic"]))
    print("dishes using each component:", r["component_reuse"])
    print(f"dishes built on components: {r['dishes_with_components']} of 24")
    print("cuisine tags:", dict(r["cuisines"].most_common()))
