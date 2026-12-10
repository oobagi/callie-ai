import csv
import importlib.util
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "fdc_nutrients.py"
spec = importlib.util.spec_from_file_location("fdc_nutrients", SCRIPT)
fdc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fdc)

SEED = """\
ingredients:
  - slug: egg-large
    name: Egg, large
    aliases: [egg]
    category: dairy-eggs
    dimension: count
    exclusion_tags: [egg, animal-product]
    provenance: {source: Callie team}
    reviewed: false
  - slug: soy-sauce
    name: Soy sauce
    aliases: [shoyu]
    category: condiments-sauces
    dimension: volume
    exclusion_tags: [soy, wheat, gluten]
    provenance: {source: Callie team}
    reviewed: false
  - slug: white-rice-long-grain-raw
    name: White rice, long-grain
    aliases: []
    category: grains-pasta
    dimension: mass
    exclusion_tags: []
    provenance: {source: Callie team}
    reviewed: false
  - slug: garam-masala
    name: Garam masala
    aliases: []
    category: spices-seasonings
    dimension: mass
    exclusion_tags: []
    provenance: {source: Callie team, notes: No FDC match.}
    reviewed: false
"""


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


@pytest.fixture
def fdc_dir(tmp_path, monkeypatch):
    """A tiny FDC download with three foods, using real SR Legacy values."""
    monkeypatch.setattr(
        fdc,
        "FDC_FOODS",
        {
            "egg-large": (171287, "large"),
            "soy-sauce": (174277, "tbsp"),
            "white-rice-long-grain-raw": (169756, None),
        },
    )
    write_csv(
        tmp_path / "food.csv",
        ["fdc_id", "data_type", "description"],
        [
            ["171287", "sr_legacy_food", "Egg, whole, raw, fresh"],
            ["174277", "sr_legacy_food", "Soy sauce made from soy and wheat (shoyu)"],
            ["169756", "sr_legacy_food", "Rice, white, long-grain, regular, raw, unenriched"],
        ],
    )
    values = {
        "171287": ["143", "0.72", "12.56", "9.51"],
        "174277": ["53", "4.93", "8.14", "0.57"],
        "169756": ["365", "79.95", "7.13", "0.66"],
    }
    write_csv(
        tmp_path / "food_nutrient.csv",
        ["fdc_id", "nutrient_id", "amount"],
        [
            [fid, nid, v]
            for fid, vals in values.items()
            for nid, v in zip(["1008", "1005", "1003", "1004"], vals, strict=True)
        ],
    )
    write_csv(
        tmp_path / "food_portion.csv",
        ["fdc_id", "amount", "modifier", "gram_weight"],
        [["171287", "1", "large", "50"], ["171287", "1", "medium", "44"]]
        + [["174277", "1", "tbsp", "16"], ["174277", "1", "cup", "255"]],
    )
    return tmp_path


def build(fdc_dir):
    return {i["slug"]: i for i in yaml.safe_load(fdc.build(SEED, [fdc_dir]))["ingredients"]}


def test_mass_uses_fdc_per_100_g(fdc_dir):
    rice = build(fdc_dir)["white-rice-long-grain-raw"]["nutrients"]
    assert rice["per"] == "100 g"
    assert "portion" not in rice
    assert (rice["kcal"], rice["carbs_g"], rice["protein_g"], rice["fat_g"]) == (
        365,
        79.95,
        7.13,
        0.66,
    )


def test_count_scales_by_portion_grams(fdc_dir):
    egg = build(fdc_dir)["egg-large"]["nutrients"]
    assert egg["per"] == "1 count"
    assert egg["portion"] == {"description": "1 large", "grams": 50}
    assert (egg["kcal"], egg["protein_g"], egg["fat_g"]) == (71.5, 6.28, 4.76)


def test_volume_scales_by_grams_per_ml(fdc_dir):
    soy = build(fdc_dir)["soy-sauce"]["nutrients"]
    assert soy["per"] == "100 mL"
    assert soy["portion"] == {"description": "1 tbsp", "grams": 16, "ml": 14.7868}
    assert (soy["kcal"], soy["carbs_g"], soy["protein_g"], soy["fat_g"]) == (
        57.35,
        5.33,
        8.81,
        0.62,
    )


def test_unmapped_ingredient_keeps_blank_nutrients(fdc_dir):
    masala = build(fdc_dir)["garam-masala"]
    assert "nutrients" not in masala
    assert masala["provenance"]["source"] == "Callie team"


def test_mapped_ingredient_cites_fdc(fdc_dir):
    egg = build(fdc_dir)["egg-large"]
    assert egg["provenance"] == {
        "source": "USDA FoodData Central",
        "url": "https://fdc.nal.usda.gov/food-details/171287/nutrients",
    }
    assert egg["nutrients"]["fdc_id"] == 171287
    assert egg["nutrients"]["data_type"] == "sr_legacy"


def test_output_is_stable(fdc_dir):
    once = fdc.build(SEED, [fdc_dir])
    assert fdc.build(once, [fdc_dir]) == once


def test_missing_portion_fails(fdc_dir, monkeypatch):
    monkeypatch.setitem(fdc.FDC_FOODS, "egg-large", (171287, "jumbo"))
    with pytest.raises(SystemExit, match="jumbo"):
        fdc.build(SEED, [fdc_dir])
