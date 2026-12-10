"""Shopping amounts in the words people shop by: "2", "1 knob", "2 bags", "1.5 lb".

A recipe needs exact grams; a shopping list needs what to pick up. This changes display only:
stored amounts stay grams, millilitres, or counts (docs/data.md#quantities-and-units), and an
amount the household typed shows exactly as typed.

- Counts round up to whole items: 1.6 cucumbers is 2.
- Pantry staples and a few produce items read as the package you buy (`PACKAGES`), sized by
  common US grocery packages. Spices with no entry read as jars.
- Everything else rounds up to a friendly amount in the household's units: 396 g is 400 g,
  11.9 oz is 12 oz, 1.1 lb is 1.5 lb.
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from planning.services.quantities import COUNT, display_units, format_quantity, split_quantity


def _plural(singular: str) -> str:
    return f"{singular}es" if singular.endswith(("ch", "x")) else f"{singular}s"


# Ingredient slug: (package, its size in stored units: grams, millilitres, or a count).
PACKAGES: dict[str, tuple[str, int]] = {
    # Produce
    "ginger-root": ("knob", 30),
    "garlic": ("head", 10),
    "scallions": ("bunch", 100),
    "cilantro": ("bunch", 60),
    "basil": ("pack", 21),
    "celery": ("bunch", 450),
    "broccoli": ("head", 350),
    "spinach": ("bag", 142),
    # Grains, pasta, and bakery
    "rice-noodles-dry": ("pack", 397),
    "penne-pasta-dry": ("box", 454),
    "rolled-oats": ("canister", 1190),
    "flour-tortilla": ("pack", 10),
    "corn-tortilla": ("pack", 30),
    "tortilla-chips": ("bag", 283),
    "whole-wheat-crackers": ("box", 255),
    # Protein and dairy
    "tofu-firm": ("block", 397),
    "deli-turkey-sliced": ("pack", 255),
    "parmesan-grated": ("container", 227),
    "milk-2-percent": ("carton", 1893),
    # Canned and jarred
    "tuna-canned-in-water": ("can", 142),
    "chickpeas-canned": ("can", 425),
    "diced-tomatoes-canned": ("can", 411),
    "crushed-tomatoes-canned": ("can", 794),
    "coconut-milk-canned": ("can", 400),
    "vegetable-broth": ("carton", 946),
    # Condiments, oils, and vinegars
    "soy-sauce": ("bottle", 296),
    "maple-syrup": ("bottle", 355),
    "honey": ("bottle", 340),
    "yellow-mustard": ("bottle", 397),
    "mayonnaise": ("jar", 850),
    "tahini": ("jar", 454),
    "peanut-butter": ("jar", 454),
    "olive-oil": ("bottle", 500),
    "canola-oil": ("bottle", 946),
    "sesame-oil": ("bottle", 148),
    "red-wine-vinegar": ("bottle", 473),
    # Baking, nuts, and seeds
    "brown-sugar": ("bag", 907),
    "cornstarch": ("box", 454),
    "baking-powder": ("can", 230),
    "salt": ("container", 737),
    "sesame-seeds": ("jar", 70),
    "pine-nuts": ("bag", 57),
    "almonds": ("bag", 454),
    # Frozen
    "edamame-shelled-frozen": ("bag", 340),
    "frozen-corn": ("bag", 340),
    "frozen-peas-and-carrots": ("bag", 340),
    # Other
    "orange-juice": ("carton", 1538),
}

# A category's package when the ingredient has no entry, like a household-only spice.
CATEGORY_PACKAGES: dict[str, tuple[str, int]] = {
    "spices-seasonings": ("jar", 57),
}

# Grams and millilitres round up to tens, ounces and spoons to whole numbers, and larger units
# to halves under 10 (quarters under 1).
_TENS = {"g", "mL"}
_WHOLE = {"oz", "tsp", "tbsp"}


def _packages(amount: Decimal, package: tuple[str, int]) -> str:
    name, size = package
    count = max(1, math.ceil(amount / size))
    return f"{count} {name if count == 1 else _plural(name)}"


def _step_up(value: Decimal, symbol: str) -> Decimal:
    if symbol in _TENS:
        step = Decimal(10)
    elif symbol in _WHOLE or value >= 10:
        step = Decimal(1)
    else:
        step = Decimal("0.5") if value >= 1 else Decimal("0.25")
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


def buy_quantity(amount: Decimal, dimension: str, units: str) -> Decimal:
    """A computed amount rounded up to what you'd buy, still in stored units (g, mL, or count).

    The list row and the Edit amount box both start from this, so they show the same number.
    """
    if dimension == COUNT:
        return Decimal(max(1, math.ceil(amount)))
    _, symbol = split_quantity(amount, dimension, units)
    factor = dict(display_units(dimension, units))[symbol]
    # Trim conversion noise first, so 454 g (1.0009 lb) stays 1 lb.
    value = (amount / factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    # Rounding up can reach the next unit (15.5 oz is 16 oz, which reads 1 lb).
    return _step_up(value, symbol) * factor


def buy_amount(
    amount: Decimal, dimension: str, units: str, *, slug: str = "", category: str = ""
) -> str:
    """What to buy for a computed amount, in shopping words."""
    package = PACKAGES.get(slug) or CATEGORY_PACKAGES.get(category)
    if package:
        return _packages(amount, package)
    return format_quantity(buy_quantity(amount, dimension, units), dimension, units)
