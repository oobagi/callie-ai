from decimal import Decimal

import pytest
from django.template import Context, Engine

from planning.services.quantities import (
    COUNT,
    MASS,
    VOLUME,
    DimensionMismatch,
    Quantity,
    QuantityError,
    format_quantity,
)


@pytest.mark.parametrize(
    ("amount", "dimension", "units", "expected"),
    [
        # Issue result
        ("1000", MASS, "us", "2.2 lb"),
        # Metric mass
        ("0.5", MASS, "metric", "0.5 g"),
        ("2.25", MASS, "metric", "2.3 g"),
        ("250", MASS, "metric", "250 g"),
        ("999.4", MASS, "metric", "999 g"),
        ("999.6", MASS, "metric", "1 kg"),
        ("1000", MASS, "metric", "1 kg"),
        ("1500", MASS, "metric", "1.5 kg"),
        ("12000", MASS, "metric", "12 kg"),
        # US mass
        ("100", MASS, "us", "3.5 oz"),
        ("28.349523125", MASS, "us", "1 oz"),
        ("453.59237", MASS, "us", "1 lb"),
        ("450", MASS, "us", "1 lb"),
        # Metric volume
        ("5", VOLUME, "metric", "5 mL"),
        ("250", VOLUME, "metric", "250 mL"),
        ("1000", VOLUME, "metric", "1 L"),
        ("1750", VOLUME, "metric", "1.8 L"),
        # US volume
        ("2.5", VOLUME, "us", "0.51 tsp"),
        ("5", VOLUME, "us", "1 tsp"),
        ("13.8", VOLUME, "us", "2.8 tsp"),  # just under 1 tbsp
        ("14.7867648", VOLUME, "us", "1 tbsp"),
        ("55", VOLUME, "us", "3.7 tbsp"),  # just under 1/4 cup
        ("30", VOLUME, "us", "2 tbsp"),
        ("59.15", VOLUME, "us", "0.25 cup"),
        ("240", VOLUME, "us", "1 cup"),
        ("500", VOLUME, "us", "2.1 cups"),
        # US volume stays in cups up to 16 cups (#96)
        ("922.7", VOLUME, "us", "3.9 cups"),  # just under 4 cups
        ("946.352946", VOLUME, "us", "4 cups"),
        ("1000", VOLUME, "us", "4.2 cups"),  # just over 4 cups
        ("2000", VOLUME, "us", "8.5 cups"),  # the issue's example
        ("3785.411784", VOLUME, "us", "16 cups"),
        # Then quarts, then gallons from 4 gallons
        ("3786", VOLUME, "us", "4 qt"),  # just over 16 cups
        ("4000", VOLUME, "us", "4.2 qt"),
        ("10000", VOLUME, "us", "11 qt"),
        ("15141.647136", VOLUME, "us", "4 gal"),
        ("20000", VOLUME, "us", "5.3 gal"),
        # Counts stay counts in both systems
        ("3", COUNT, "metric", "3"),
        ("3", COUNT, "us", "3"),
        ("1.5", COUNT, "us", "1.5"),
    ],
)
def test_format_quantity(amount, dimension, units, expected):
    assert format_quantity(Decimal(amount), dimension, units) == expected


def test_tiny_amount_never_shows_zero():
    assert format_quantity(Decimal("0.001"), MASS, "metric") == "0.01 g"


@pytest.mark.parametrize("amount", ["0", "-1", "-0.5"])
def test_zero_or_negative_rejected(amount):
    with pytest.raises(QuantityError):
        Quantity(Decimal(amount), MASS)
    with pytest.raises(QuantityError):
        format_quantity(Decimal(amount), MASS, "us")


@pytest.mark.parametrize("amount", ["abc", None, "NaN", "Infinity", True])
def test_non_amounts_rejected(amount):
    with pytest.raises(QuantityError):
        Quantity(amount, MASS)


def test_unknown_dimension_and_units_rejected():
    with pytest.raises(QuantityError):
        Quantity(Decimal(1), "density")
    with pytest.raises(QuantityError):
        format_quantity(Decimal(1), MASS, "imperial")


def test_float_input_is_exact():
    assert Quantity(0.1, MASS).amount == Decimal("0.1")


def test_add_same_dimension():
    total = Quantity(Decimal(200), MASS) + Quantity(Decimal("300.5"), MASS)
    assert total == Quantity(Decimal("500.5"), MASS)


def test_no_mass_volume_mixing():
    flour = Quantity(Decimal(100), MASS)
    milk = Quantity(Decimal(100), VOLUME)
    with pytest.raises(DimensionMismatch):
        flour + milk
    with pytest.raises(DimensionMismatch):
        _ = flour < milk
    with pytest.raises(DimensionMismatch):
        format_quantity(flour, VOLUME, "us")


def test_scale_and_compare():
    rice = Quantity(Decimal(150), MASS)
    assert rice * 2 == Quantity(Decimal(300), MASS)
    assert Decimal("1.5") * rice == Quantity(Decimal(225), MASS)
    assert rice < rice * 2
    with pytest.raises(QuantityError):
        rice * 0


def test_display_never_changes_stored_value():
    quantity = Quantity(Decimal(1000), MASS)
    assert quantity.format("us") == "2.2 lb"
    assert quantity.format("metric") == "1 kg"
    assert quantity.amount == Decimal(1000)
    assert quantity.unit == "g"
    assert str(quantity) == "1 kg"


@pytest.fixture
def engine():
    return Engine(libraries={"quantities": "planning.templatetags.quantities"})


def render(engine, source, **context):
    return engine.from_string("{% load quantities %}" + source).render(Context(context))


def test_tag_uses_display_units(engine):
    out = render(engine, "{% quantity amount 'mass' %}", amount=Decimal(1000), display_units="us")
    assert out == "2.2 lb"


def test_tag_falls_back_to_metric(engine):
    assert render(engine, "{% quantity amount 'mass' %}", amount=Decimal(1000)) == "1 kg"
    out = render(engine, "{% quantity amount 'volume' %}", amount=Decimal(250), display_units="x")
    assert out == "250 mL"


def test_tag_accepts_quantity(engine):
    q = Quantity(Decimal(500), VOLUME)
    assert render(engine, "{% quantity q %}", q=q, display_units="us") == "2.1 cups"
    assert render(engine, "{% quantity q %}", q=q) == "500 mL"


@pytest.mark.parametrize(
    ("amount", "dimension", "expected"),
    [
        ("14.7", VOLUME, "1 tbsp"),  # 2.98 tsp rounds to 3 tsp
        ("58.9", VOLUME, "0.25 cup"),  # 3.98 tbsp rounds to 4 tbsp
        ("3780", VOLUME, "16 cups"),  # 15.98 cups stays in cups at 16 cups
        ("15100", VOLUME, "4 gal"),  # 15.96 qt rounds to 16 qt
    ],
)
def test_rounding_up_moves_to_next_unit(amount, dimension, expected):
    assert format_quantity(Decimal(amount), dimension, "us") == expected


def test_tag_loads_from_installed_planning_app():
    from django.template import Template

    out = Template("{% load quantities %}{% quantity amount 'mass' %}").render(
        Context({"amount": Decimal("1000"), "display_units": "us"})
    )
    assert out == "2.2 lb"
