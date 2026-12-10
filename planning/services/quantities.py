"""Metric quantities and display conversion.

Amounts are stored as Decimals in grams (mass), millilitres (volume), or plain
counts. Conversion and rounding happen only when an amount is formatted for
display, so switching display units never changes a stored value. There is no
mass to volume conversion and no ingredient density table.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MASS = "mass"
VOLUME = "volume"
COUNT = "count"
DIMENSIONS = (MASS, VOLUME, COUNT)

METRIC = "metric"
US = "us"
UNIT_SYSTEMS = (METRIC, US)

BASE_UNITS = {MASS: "g", VOLUME: "mL", COUNT: ""}


class QuantityError(ValueError):
    """An amount, dimension, or unit system that the table can't handle."""


class DimensionMismatch(QuantityError):
    """Two quantities in different dimensions were combined."""


@dataclass(frozen=True)
class _Unit:
    symbol: str
    factor: Decimal  # base units (g or mL) per one of this unit
    minimum: Decimal  # smallest base amount shown in this unit
    above: bool = False  # take over only above minimum, so minimum itself stays in the smaller unit

    def reached_by(self, base: Decimal) -> bool:
        return base > self.minimum if self.above else base >= self.minimum


# Exact definitions: 1 oz = 28.349523125 g, 1 US tsp = 4.92892159375 mL.
_OZ = Decimal("28.349523125")
_TSP = Decimal("4.92892159375")
_TBSP = _TSP * 3
_FL_OZ = _TBSP * 2
_CUP = _FL_OZ * 8
_QUART = _CUP * 4
_GALLON = _QUART * 4

# Smallest unit first. A larger unit takes over once the amount reaches its minimum.
_TABLE: dict[tuple[str, str], tuple[_Unit, ...]] = {
    (MASS, METRIC): (
        _Unit("g", Decimal(1), Decimal(0)),
        _Unit("kg", Decimal(1000), Decimal(1000)),
    ),
    (MASS, US): (
        _Unit("oz", _OZ, Decimal(0)),
        _Unit("lb", _OZ * 16, _OZ * 16),
    ),
    (VOLUME, METRIC): (
        _Unit("mL", Decimal(1), Decimal(0)),
        _Unit("L", Decimal(1000), Decimal(1000)),
    ),
    # tsp under 1 tbsp, tbsp under 1/4 cup, cups up to 16 cups like a recipe card,
    # quarts above that, and gallons from 4 gallons.
    (VOLUME, US): (
        _Unit("tsp", _TSP, Decimal(0)),
        _Unit("tbsp", _TBSP, _TBSP),
        _Unit("cups", _CUP, _CUP / 4),
        _Unit("qt", _QUART, _CUP * 16, above=True),
        _Unit("gal", _GALLON, _GALLON * 4),
    ),
}


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, bool):
        raise QuantityError(f"Not an amount: {value!r}")
    if isinstance(value, float):
        value = str(value)  # avoid binary float noise like 0.1000000000000000055
    try:
        amount = Decimal(value)  # type: ignore[arg-type]
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise QuantityError(f"Not an amount: {value!r}") from exc
    if not amount.is_finite():
        raise QuantityError(f"Not an amount: {value!r}")
    return amount


def _check_dimension(dimension: str) -> str:
    if dimension not in DIMENSIONS:
        raise QuantityError(f"Unknown dimension {dimension!r}; use one of {DIMENSIONS}")
    return dimension


def _check_units(units: str) -> str:
    if units not in UNIT_SYSTEMS:
        raise QuantityError(f"Unknown units {units!r}; use one of {UNIT_SYSTEMS}")
    return units


def _round(value: Decimal) -> Decimal:
    """Round for display: 2 places under 1, 1 place under 10, whole numbers above."""
    if value < 1:
        places = Decimal("0.01")
    elif value < 10:
        places = Decimal("0.1")
    else:
        places = Decimal(1)
    return value.quantize(places, rounding=ROUND_HALF_UP)


def _number(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


@dataclass(frozen=True)
class Quantity:
    """A positive amount in base units (g, mL, or count) for one dimension."""

    amount: Decimal
    dimension: str

    def __post_init__(self) -> None:
        amount = _to_decimal(self.amount)
        if amount <= 0:
            raise QuantityError(f"Amount must be greater than zero, got {amount}")
        object.__setattr__(self, "amount", amount)
        _check_dimension(self.dimension)

    def _same_dimension(self, other: object) -> Quantity:
        if not isinstance(other, Quantity):
            raise TypeError(f"Expected a Quantity, got {type(other).__name__}")
        if other.dimension != self.dimension:
            raise DimensionMismatch(f"Can't combine {self.dimension} with {other.dimension}")
        return other

    def __add__(self, other: object) -> Quantity:
        other = self._same_dimension(other)
        return Quantity(self.amount + other.amount, self.dimension)

    def __mul__(self, factor: object) -> Quantity:
        return Quantity(self.amount * _to_decimal(factor), self.dimension)

    __rmul__ = __mul__

    def __lt__(self, other: object) -> bool:
        return self.amount < self._same_dimension(other).amount

    def __le__(self, other: object) -> bool:
        return self.amount <= self._same_dimension(other).amount

    def __gt__(self, other: object) -> bool:
        return self.amount > self._same_dimension(other).amount

    def __ge__(self, other: object) -> bool:
        return self.amount >= self._same_dimension(other).amount

    @property
    def unit(self) -> str:
        """The stored base unit: "g", "mL", or "" for counts."""
        return BASE_UNITS[self.dimension]

    def format(self, units: str = METRIC) -> str:
        return format_quantity(self.amount, self.dimension, units)

    def __str__(self) -> str:
        return self.format(METRIC)


def format_quantity(amount: object, dimension: str, units: str = METRIC) -> str:
    """Format a stored base amount for display, for example "2.2 lb" or "250 mL".

    Counts stay plain numbers in both systems; the caller adds the noun.
    """
    number, symbol = split_quantity(amount, dimension, units)
    if symbol == "cups" and Decimal(number) <= 1:
        symbol = "cup"  # "1 cup", "0.5 cup", like recipe cards
    return f"{number} {symbol}" if symbol else number


def display_units(dimension: str, units: str = METRIC) -> list[tuple[str, Decimal]]:
    """The units an amount can show in, smallest first, as (symbol, base units per one).

    Empty for counts. Symbols are the ones `split_quantity` returns, like "cups".
    """
    _check_units(units)
    if _check_dimension(dimension) == COUNT:
        return []
    return [(unit.symbol, unit.factor) for unit in _TABLE[(dimension, units)]]


def split_quantity(amount: object, dimension: str, units: str = METRIC) -> tuple[str, str]:
    """A stored base amount as the number and unit it displays in: ("2.2", "lb").

    The unit is "" for counts and always a `display_units` symbol, so one cup is ("1", "cups").
    """
    quantity = amount if isinstance(amount, Quantity) else Quantity(amount, dimension)
    if quantity.dimension != dimension:
        raise DimensionMismatch(f"Quantity is {quantity.dimension}, not {dimension}")
    _check_units(units)
    base = quantity.amount

    if dimension == COUNT:
        return _number(_display_value(_round(base))), ""

    ladder = _TABLE[(dimension, units)]
    index = max(i for i, unit in enumerate(ladder) if unit.reached_by(base))
    value = _round(base / ladder[index].factor)
    # Rounding up can reach the next unit's threshold (999.6 g shows as 1 kg).
    while index + 1 < len(ladder) and ladder[index + 1].reached_by(value * ladder[index].factor):
        index += 1
        unit = ladder[index]
        # Show at least the threshold so 15.9 oz reads "1 lb", not "0.99 lb".
        value = max(_round(base / unit.factor), _round(unit.minimum / unit.factor))
    return _number(_display_value(value)), ladder[index].symbol


def _display_value(value: Decimal) -> Decimal:
    # A positive amount never shows as 0; the smallest shown step is 0.01.
    return value if value > 0 else Decimal("0.01")


# Words people type for each unit, in either system. Counts take no unit.
_UNIT_WORDS: dict[str, dict[str, Decimal]] = {
    MASS: {
        "g": Decimal(1),
        "gram": Decimal(1),
        "grams": Decimal(1),
        "kg": Decimal(1000),
        "oz": _OZ,
        "ounce": _OZ,
        "ounces": _OZ,
        "lb": _OZ * 16,
        "lbs": _OZ * 16,
        "pound": _OZ * 16,
        "pounds": _OZ * 16,
    },
    VOLUME: {
        "ml": Decimal(1),
        "l": Decimal(1000),
        "tsp": _TSP,
        "teaspoon": _TSP,
        "teaspoons": _TSP,
        "tbsp": _TBSP,
        "tablespoon": _TBSP,
        "tablespoons": _TBSP,
        "fl oz": _FL_OZ,
        "cup": _CUP,
        "cups": _CUP,
        "qt": _QUART,
        "quart": _QUART,
        "quarts": _QUART,
        "gal": _GALLON,
        "gallon": _GALLON,
        "gallons": _GALLON,
    },
    COUNT: {"": Decimal(1)},
}

_VULGAR_FRACTIONS = {
    "¼": "1/4",
    "½": "1/2",
    "¾": "3/4",
    "⅓": "1/3",
    "⅔": "2/3",
    "⅛": "1/8",
}


def _fraction(part: str) -> Decimal:
    top, _, bottom = part.partition("/")
    numerator, denominator = _to_decimal(top), _to_decimal(bottom)
    if denominator == 0:
        raise QuantityError(f"Not an amount: {part!r}")
    return numerator / denominator


def _parse_number(text: str) -> Decimal:
    """ "2", "0.5", "1/4", "1 1/2", or "1½" as a Decimal.

    Two parts are allowed only as a whole number then a fraction, so "1 2" is an error, not 3.
    """
    for glyph, fraction in _VULGAR_FRACTIONS.items():
        text = text.replace(glyph, f" {fraction}")
    parts = text.split()
    if not parts:
        raise QuantityError("Enter an amount.")
    if len(parts) == 1:
        part = parts[0]
        return _fraction(part) if "/" in part else _to_decimal(part)
    whole, fraction = parts if len(parts) == 2 else ("", "")
    if not (whole.isascii() and whole.isdigit()) or "/" not in fraction:
        raise QuantityError(f"Not an amount: {text.strip()!r}")
    return Decimal(whole) + _fraction(fraction)


def parse_quantity(text: str, dimension: str) -> Quantity:
    """Read a typed amount such as "2 oz", "1/4 cup", "250 g", or "½" into base units.

    Accepts metric and US units for the dimension, so either display setting round-trips the
    text `format_quantity` shows. Counts take a bare number.
    """
    _check_dimension(dimension)
    cleaned = " ".join(str(text).strip().lower().replace(",", "").split())
    words = _UNIT_WORDS[dimension]
    # Longest unit first, so "fl oz" wins over "oz".
    for word in sorted(words, key=len, reverse=True):
        if word and cleaned.endswith(word):
            number = cleaned[: -len(word)].strip()
            if number and (number[-1].isdigit() or number[-1] in _VULGAR_FRACTIONS):
                return Quantity(_parse_number(number) * words[word], dimension)
    if dimension != COUNT:
        raise QuantityError(
            "Add a unit, like 2 oz or 250 g."
            if dimension == MASS
            else "Add a unit, like 1/4 cup or 60 mL."
        )
    return Quantity(_parse_number(cleaned), dimension)
