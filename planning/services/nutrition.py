"""Estimated calories, carbs, protein, and fat (docs/nutrition.md#calculation).

Every number comes from the catalog's FDC ingredient values; nothing is stored. A recipe counts
only if every flattened ingredient has values, otherwise it has no data and adds nothing to any
total. Values are kept at full precision; templates round them for display.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from catalog.models import Dimension, RecipeKind, RecipeVersion
from planning.models import Meal, PlanState
from planning.services.graph import ComponentGraph, GraphValidationError, load_graph

HUNDRED = Decimal(100)
LABELS = {"carbs": "Carbs", "protein": "Protein", "fat": "Fat"}
# Energy per gram of each macro, for the split of macro calories.
KCAL_PER_GRAM = {"carbs": Decimal(4), "protein": Decimal(4), "fat": Decimal(9)}
WEEK_DAYS = 7


def _round(value: Decimal, step: Decimal) -> int:
    return int((value / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step)


@dataclass(frozen=True)
class Macros:
    """Energy (kcal) and grams of carbs, protein, and fat, at full precision."""

    kcal: Decimal = Decimal(0)
    carbs: Decimal = Decimal(0)
    protein: Decimal = Decimal(0)
    fat: Decimal = Decimal(0)

    def __add__(self, other: Macros) -> Macros:
        return Macros(
            self.kcal + other.kcal,
            self.carbs + other.carbs,
            self.protein + other.protein,
            self.fat + other.fat,
        )

    def __mul__(self, factor: Decimal | int) -> Macros:
        factor = Decimal(factor)
        return Macros(
            self.kcal * factor, self.carbs * factor, self.protein * factor, self.fat * factor
        )

    __rmul__ = __mul__

    def __truediv__(self, divisor: Decimal | int) -> Macros:
        return self * (Decimal(1) / Decimal(divisor))

    @property
    def percents(self) -> dict[str, Decimal]:
        """Each macro's share of macro calories (carbs x 4, protein x 4, fat x 9), 0 to 100."""
        energy = {name: getattr(self, name) * per_gram for name, per_gram in KCAL_PER_GRAM.items()}
        total = sum(energy.values(), Decimal(0))
        if total <= 0:
            return dict.fromkeys(KCAL_PER_GRAM, Decimal(0))
        return {name: value * HUNDRED / total for name, value in energy.items()}

    # Display values (docs/nutrition.md#calculation, step 5).

    @property
    def kcal_shown(self) -> int:
        """kcal rounded to the nearest 10."""
        return _round(self.kcal, Decimal(10))

    @property
    def grams_shown(self) -> dict[str, int]:
        """Carbs, protein, and fat rounded to the nearest gram."""
        return {name: _round(getattr(self, name), Decimal(1)) for name in KCAL_PER_GRAM}

    @property
    def percents_shown(self) -> dict[str, int]:
        """Percent of macro calories, as whole numbers."""
        return {name: _round(value, Decimal(1)) for name, value in self.percents.items()}

    @property
    def legend(self) -> list[dict]:
        """Rows for a split bar and its legend: key, label, grams, percent, and bar width."""
        grams, shown, widths = self.grams_shown, self.percents_shown, self.percents
        return [
            {
                "key": key,
                "label": label,
                "grams": grams[key],
                "percent": shown[key],
                "width": f"{widths[key]:.2f}",
            }
            for key, label in LABELS.items()
        ]


ZERO = Macros()


def _ingredient_macros(ingredient, amount: Decimal) -> Macros | None:
    """Values for `amount` (g, mL, or count) of an ingredient, or None if it has none."""
    if not ingredient.has_nutrients:
        return None
    if ingredient.unit_dimension == Dimension.COUNT:
        factor = Decimal(amount)
    else:  # mass and volume values are per 100 g or 100 mL
        factor = Decimal(amount) / HUNDRED
    return Macros(
        ingredient.kcal * factor,
        ingredient.carbs_g * factor,
        ingredient.protein_g * factor,
        ingredient.fat_g * factor,
    )


def _servings_per_batch(version: RecipeVersion) -> Decimal:
    """How many servings one batch of the stated yield makes."""
    if version.recipe.kind == RecipeKind.COMPONENT:
        return version.yield_amount / version.serving_amount
    return Decimal(version.yield_amount)


def _per_serving(graph: ComponentGraph) -> dict[int, Macros | None]:
    """Per-serving values for every version in the graph; None where any ingredient lacks data.

    A component's share is its batch values scaled by the amount used over its yield.
    """
    per_batch: dict[int, Macros | None] = {}
    for version_id in graph.order:
        total: Macros | None = ZERO
        for line in graph.ingredients.get(version_id, ()):
            values = _ingredient_macros(line.ingredient, line.amount)
            if values is None:
                total = None
                break
            total += values
        if total is not None:
            for line in graph.components.get(version_id, ()):
                child = per_batch[line.child_id]
                if child is None:
                    total = None
                    break
                total += child * (Decimal(line.amount) / graph.versions[line.child_id].yield_amount)
        per_batch[version_id] = total

    result = {}
    for version_id, total in per_batch.items():
        version = graph.versions[version_id]
        if total is None or (
            version.recipe.kind == RecipeKind.COMPONENT and not version.serving_amount
        ):
            result[version_id] = None
        else:
            result[version_id] = total / _servings_per_batch(version)
    return result


def _versions_per_serving(
    versions: Iterable[RecipeVersion], household_id: int | None
) -> dict[int, Macros | None]:
    """Per-serving values for `versions`, loading their component graph once.

    A version whose graph is broken has no data; the others still count.
    """
    versions = {version.pk: version for version in versions}
    if not versions:
        return {}
    try:
        values = _per_serving(load_graph(versions.values(), household_id))
    except GraphValidationError:
        values = {}
        for version in versions.values():
            try:
                values[version.pk] = _per_serving(load_graph([version], household_id))[version.pk]
            except GraphValidationError:
                values[version.pk] = None
    return {pk: values.get(pk) for pk in versions}


def recipe_nutrition(version: RecipeVersion) -> Macros | None:
    """Values for one standard serving of `version`, or None when any ingredient lacks data."""
    return _versions_per_serving([version], version.household_id)[version.pk]


# The week.


@dataclass(frozen=True)
class MealNutrition:
    """One meal in a view. `share` is servings for the view: an eater's or the household's."""

    meal: Meal
    per_serving: Macros | None
    share: Decimal

    @property
    def has_data(self) -> bool:
        return self.per_serving is not None

    @property
    def macros(self) -> Macros | None:
        return None if self.per_serving is None else self.per_serving * self.share


@dataclass(frozen=True)
class DayNutrition:
    date: datetime.date
    macros: Macros
    counted: int


@dataclass(frozen=True)
class TopRecipe:
    """A week's recipe for "Highest in calories": its slots, days, and kcal per meal."""

    version: RecipeVersion
    slots: tuple[str, ...]
    days: tuple[datetime.date, ...]
    macros: Macros


@dataclass
class WeekNutrition:
    """A calendar week for one eater (`member`) or the household (`member` None)."""

    start: datetime.date
    member: object = None
    meals: list[MealNutrition] = field(default_factory=list)

    @property
    def end(self) -> datetime.date:
        return self.start + datetime.timedelta(days=WEEK_DAYS - 1)

    @property
    def total_meals(self) -> int:
        return len(self.meals)

    @property
    def counted_meals(self) -> int:
        return sum(1 for meal in self.meals if meal.has_data)

    @property
    def is_partial(self) -> bool:
        return self.counted_meals < self.total_meals

    @property
    def missing_titles(self) -> list[str]:
        """Titles of the week's recipes with no data, in meal order, each once."""
        titles = (meal.meal.recipe_version.title for meal in self.meals if not meal.has_data)
        return list(dict.fromkeys(titles))

    @property
    def days(self) -> list[DayNutrition]:
        """Mon to Sun, each the sum of that day's counted meals."""
        totals = defaultdict(lambda: ZERO)
        counts = defaultdict(int)
        for meal in self.meals:
            if meal.has_data:
                totals[meal.meal.date] += meal.macros
                counts[meal.meal.date] += 1
        return [
            DayNutrition(day, totals[day], counts[day])
            for day in (self.start + datetime.timedelta(days=n) for n in range(WEEK_DAYS))
        ]

    @property
    def total(self) -> Macros:
        return sum((meal.macros for meal in self.meals if meal.has_data), ZERO)

    @property
    def days_counted(self) -> int:
        return sum(1 for day in self.days if day.counted)

    @property
    def daily_average(self) -> Macros | None:
        """Week total over days with at least one counted meal, or None if there are none."""
        days = self.days_counted
        return self.total / days if days else None

    @property
    def top_recipes(self) -> list[TopRecipe]:
        """Recipes with data, highest kcal per meal first. A recipe served at different shares
        shows its highest meal."""
        grouped: dict[int, list[MealNutrition]] = defaultdict(list)
        for meal in self.meals:
            if meal.has_data:
                grouped[meal.meal.recipe_version_id].append(meal)
        rows = []
        for meals in grouped.values():
            best = max((meal.macros for meal in meals), key=lambda macros: macros.kcal)
            rows.append(
                TopRecipe(
                    version=meals[0].meal.recipe_version,
                    slots=tuple(dict.fromkeys(meal.meal.slot for meal in meals)),
                    days=tuple(sorted({meal.meal.date for meal in meals})),
                    macros=best,
                )
            )
        return sorted(rows, key=lambda row: (-row.macros.kcal, row.version.title))


def _eater_share(meal: Meal, eaters: list, member) -> Decimal:
    """The member's servings of a meal: their portion size, scaled by a servings override."""
    portion = Decimal(member.portion_size)
    if meal.servings_override is None:
        return portion
    default = sum((Decimal(eater.portion_size) for eater in eaters), Decimal(0))
    return Decimal(meal.servings_override) * portion / default if default else Decimal(0)


def _household_share(meal: Meal, eaters: list) -> Decimal:
    if meal.servings_override is not None:
        return Decimal(meal.servings_override)
    return sum((Decimal(eater.portion_size) for eater in eaters), Decimal(0))


def _week_meals(household, start: datetime.date) -> tuple[list[Meal], dict[int, Macros | None]]:
    """Every dated meal in the week across the household's plans, and per-serving values."""
    end = start + datetime.timedelta(days=WEEK_DAYS - 1)
    meals = list(
        Meal.objects.filter(plan__household=household, date__range=(start, end))
        .exclude(plan__state=PlanState.REMOVED)
        .select_related("recipe_version__recipe")
        .prefetch_related("eaters")
        .order_by("date", "slot_index", "pk")
    )
    values = _versions_per_serving((meal.recipe_version for meal in meals), household.pk)
    return meals, values


def _view(meals, values, start, member) -> WeekNutrition:
    week = WeekNutrition(start=start, member=member)
    for meal in meals:
        eaters = list(meal.eaters.all())
        if member is None:
            share = _household_share(meal, eaters)
        elif any(eater.pk == member.pk for eater in eaters):
            share = _eater_share(meal, eaters, member)
        else:
            continue
        week.meals.append(MealNutrition(meal, values[meal.recipe_version_id], share))
    return week


def _check_member(household, member) -> None:
    if member is not None and member.household_id != household.pk:
        raise ValueError("That eater isn't in this household.")


def week_nutrition(household, week_start: datetime.date, member=None) -> WeekNutrition:
    """The calendar week starting `week_start` for one eater, or the household if `member` is
    None. Covers every dated meal that week, whatever plan it came from."""
    _check_member(household, member)
    meals, values = _week_meals(household, week_start)
    return _view(meals, values, week_start, member)


def week_nutrition_by_eater(
    household, week_start: datetime.date, members: Iterable
) -> tuple[list[WeekNutrition], WeekNutrition]:
    """Each member's week and the household's, from one read of the week's meals."""
    members = list(members)
    for member in members:
        _check_member(household, member)
    meals, values = _week_meals(household, week_start)
    return (
        [_view(meals, values, week_start, member) for member in members],
        _view(meals, values, week_start, None),
    )
