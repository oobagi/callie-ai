"""Seed validators: each rule has a bad sample under tests/fixtures/seed/bad/<case>/.

A case's files are copied over the valid sample seed. The test expects exactly one error in
the case's own files, so a bad file proves its rule and nothing else fires there.
"""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from catalog.seed import SeedError, validate_seed
from catalog.seed.validators import to_decimal

REPO = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "seed"

# case folder -> (slug on the error, text the message contains)
CASES = {
    # Unique, well-formed slugs
    "duplicate-slug": ("stovetop", "duplicate equipment slug"),
    "bad-slug": (None, "slug `Big Pot` must be lowercase"),
    "file-name-mismatch": ("other-name", "file name must match the slug"),
    # Valid references
    "unknown-ingredient": ("ref-ingredient", "unknown ingredient `saffron`"),
    "unknown-equipment": ("ref-equipment", "unknown equipment `wok`"),
    "unknown-storage-rule": ("ref-storage", "unknown storage rule `pickles`"),
    "unknown-component": ("ref-component", "unknown recipe `sauce`"),
    "component-not-component": ("ref-dish", "`bowl` is a dish, not a component"),
    "reviewed-uses-unreviewed": ("reviewed-egg", "can't use unreviewed ingredient `egg`"),
    # Known units and matching units
    "unknown-unit": ("cup-unit", "unknown unit `cup`"),
    "line-unit-mismatch": ("water-grams", "must match the ingredient's unit `mL`"),
    "component-unit-mismatch": ("rice-count", "must match the component's yield unit `g`"),
    "dish-yield-not-count": ("grams-dish", "`yield.unit` must be count"),
    "serving-unit-mismatch": ("sauce", "`serving_amount.unit` must equal `yield.unit` (mL)"),
    "component-missing-serving": ("sauce", "a component needs `serving_amount`"),
    # Positive amounts and yields
    "zero-amount": ("zero-amount", "amount must be a positive number"),
    "string-amount": ("string-amount", "amount must be a positive number"),
    "negative-yield": ("negative-yield", "yield: amount must be a positive number"),
    # Component graph
    "component-cycle": ("cycle-a", "component cycle: cycle-a -> cycle-b -> cycle-a"),
    "component-too-deep": ("deep-top", "components nest more than 4 levels deep"),
    # Step dependencies
    "step-unknown-after": ("step-unknown", "`after` points to unknown step `prep`"),
    "step-later-after": ("step-later", "`after` must list earlier steps, not `serve`"),
    "step-cycle": ("step-cycle", "step dependencies form a cycle"),
    "step-duplicate-id": ("step-dupe", "duplicate step id"),
    "step-negative-minutes": ("step-minutes", "`active_minutes` must be a whole number"),
    # Storage rules
    "missing-storage-rule": ("no-storage", "missing `storage_rule`"),
    "storage-rule-no-source": ("leftovers", "`sources` needs at least one source"),
    "storage-rule-zero-days": ("leftovers", "`fridge_days` must be a positive whole number"),
    # No prices, no nutrition on recipes
    "price-on-ingredient": ("salt", "price data is not allowed (`price_per_kg`)"),
    "price-on-recipe": ("priced", "price data is not allowed (`cost`)"),
    "nutrition-on-recipe": ("nutrition", "recipes can't carry nutrition (`nutrients`)"),
    # Ingredient nutrients
    "nutrients-no-fdc-id": ("salt", "nutrient values need an FDC ID"),
    "nutrients-negative": ("salt", "`nutrients.kcal` must be a non-negative number"),
    "nutrients-ml-no-portion": ("milk", "a `100 mL` basis needs `nutrients.portion`"),
    "nutrients-count-no-portion": ("banana", "a `1 count` basis needs `nutrients.portion`"),
    "nutrients-wrong-basis": ("salt", "`nutrients.per` must be `100 g` for a mass ingredient"),
    # Vocabularies
    "unknown-category": ("salt", "unknown category `minerals`"),
    "unknown-exclusion-tag": ("shrimp", "unknown exclusion tag `shellfish`"),
    "unknown-dimension": ("salt", "unknown dimension `weight`"),
    "shoppable-not-boolean": ("ice", "`shoppable` must be true or false"),
}


def build_seed(tmp_path: Path, case: str | None = None) -> Path:
    seed = tmp_path / "seed"
    shutil.copytree(FIXTURES / "valid", seed)
    if case:
        shutil.copytree(FIXTURES / "bad" / case, seed, dirs_exist_ok=True)
    return seed


def case_files(case: str) -> set[str]:
    folder = FIXTURES / "bad" / case
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*.yaml")}


def test_real_seed_is_valid():
    assert validate_seed(REPO / "seed") == []


def test_valid_sample_is_valid(tmp_path):
    assert validate_seed(build_seed(tmp_path)) == []


def test_every_bad_sample_has_a_case():
    assert {p.name for p in (FIXTURES / "bad").iterdir()} == set(CASES)


@pytest.mark.parametrize("case", sorted(CASES))
def test_bad_sample_reports_one_error(tmp_path, case):
    slug, text = CASES[case]
    errors = validate_seed(build_seed(tmp_path, case))
    mine = [e for e in errors if e.file in case_files(case)]
    assert len(mine) == 1, "\n".join(map(str, errors))
    assert mine[0].slug == slug
    assert text in mine[0].message


def test_reports_every_problem_not_just_the_first(tmp_path):
    seed = build_seed(tmp_path, "unknown-unit")
    shutil.copytree(FIXTURES / "bad" / "zero-amount", seed, dirs_exist_ok=True)
    slugs = {e.slug for e in validate_seed(seed)}
    assert {"cup-unit", "zero-amount"} <= slugs


def test_invalid_yaml_is_an_error(tmp_path):
    # Written here, not as a fixture, because the repo's check-yaml hook rejects broken YAML.
    seed = build_seed(tmp_path)
    (seed / "recipes" / "broken.yaml").write_text("slug: broken\ntitle: [unclosed\n")
    errors = validate_seed(seed)
    assert len(errors) == 1
    assert errors[0].file == "recipes/broken.yaml"
    assert "not valid YAML" in errors[0].message


def test_missing_files_are_errors(tmp_path):
    errors = validate_seed(tmp_path)
    assert {e.file for e in errors} == {
        "ingredients.yaml",
        "equipment.yaml",
        "storage_rules.yaml",
        "recipes",
    }


def test_seed_error_reads_as_file_slug_message():
    assert str(SeedError("recipes/a.yaml", "a", "bad")) == "recipes/a.yaml [a]: bad"
    assert str(SeedError("seed.yaml", None, "bad")) == "seed.yaml: bad"


def test_amounts_load_as_decimal_through_str():
    assert to_decimal(0.1) == Decimal("0.1")
    assert to_decimal(330) == Decimal("330")
    assert to_decimal(True) is None
    assert to_decimal("1") is None
    assert to_decimal(float("inf")) is None
