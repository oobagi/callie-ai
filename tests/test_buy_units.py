"""Shopping amounts in shopping words (planning/services/buy_units.py)."""

from decimal import Decimal

import pytest

from planning.services.buy_units import buy_amount, buy_quantity
from planning.services.quantities import COUNT, MASS, US, VOLUME, format_quantity


@pytest.mark.parametrize(
    ("amount", "expected"),
    [("1.6", "2"), ("0.75", "1"), ("3", "3"), ("0.01", "1")],
)
def test_counts_round_up_to_whole_items(amount, expected):
    assert buy_amount(Decimal(amount), COUNT, "us") == expected


@pytest.mark.parametrize(
    ("slug", "dimension", "amount", "expected"),
    [
        ("ginger-root", MASS, "13", "1 knob"),
        ("ginger-root", MASS, "70", "3 knobs"),
        ("edamame-shelled-frozen", MASS, "500", "2 bags"),
        ("scallions", MASS, "40", "1 bunch"),
        ("scallions", MASS, "150", "2 bunches"),
        ("penne-pasta-dry", MASS, "600", "2 boxes"),
        ("soy-sauce", VOLUME, "30", "1 bottle"),
        ("rolled-oats", MASS, "240", "1 canister"),
        ("garlic", COUNT, "4", "1 head"),
    ],
)
def test_pantry_staples_read_as_packages(slug, dimension, amount, expected):
    assert buy_amount(Decimal(amount), dimension, "us", slug=slug) == expected
    assert buy_amount(Decimal(amount), dimension, "metric", slug=slug) == expected


def test_a_spice_without_an_entry_reads_as_a_jar():
    assert buy_amount(Decimal(3), MASS, "metric", category="spices-seasonings") == "1 jar"


@pytest.mark.parametrize(
    ("amount", "units", "expected"),
    [
        ("13", "metric", "20 g"),
        ("396", "metric", "400 g"),
        ("330", "metric", "330 g"),
        ("995", "metric", "1 kg"),
        ("1234", "metric", "1.5 kg"),
        ("340", "us", "12 oz"),
        ("440", "us", "1 lb"),  # 15.5 oz rounds up to 16 oz, which reads 1 lb
        ("454", "us", "1 lb"),
        ("500", "us", "1.5 lb"),
        ("907.2", "us", "2 lb"),
        ("6000", "us", "14 lb"),
    ],
)
def test_other_weights_round_up_to_a_friendly_amount(amount, units, expected):
    assert buy_amount(Decimal(amount), MASS, units, slug="chicken-thigh-boneless-raw") == expected


@pytest.mark.parametrize(
    ("amount", "units", "expected"),
    [("45", "metric", "50 mL"), ("1100", "metric", "1.5 L"), ("10", "us", "1 tbsp")],
)
def test_volumes_round_up_too(amount, units, expected):
    assert buy_amount(Decimal(amount), VOLUME, units) == expected


@pytest.mark.parametrize(
    ("amount", "dimension", "units"),
    [("225", MASS, "metric"), ("1.6", COUNT, "us"), ("310", MASS, US), ("200", VOLUME, US)],
)
def test_buy_quantity_is_what_the_row_shows(amount, dimension, units):
    rounded = buy_quantity(Decimal(amount), dimension, units)
    assert format_quantity(rounded, dimension, units) == buy_amount(
        Decimal(amount), dimension, units
    )
    assert rounded >= Decimal(amount)
