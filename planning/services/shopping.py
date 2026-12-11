"""Shopping lines and the household shopping list (docs/shopping.md).

Each cooking batch expands once into its recipe version's own ingredient lines, scaled by
`batch amount / yield`. Components come from their own batches, so a bowl's rice is counted once,
as raw rice in the rice batch (docs/data.md#components). Ingredients that aren't `shoppable`
(water) are left out.

A dated plan's lines are saved as ShoppingItem rows keyed by (plan, cook date, ingredient, unit
dimension). Rebuilds keep those rows, so checks and edited amounts stay on lines that still exist,
and Sunday's rice never shares a check with Wednesday's. The household list merges the lines of
every dated plan cooked in a date range (one calendar week on the page, one section per cook
date) and adds the household's own items.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q

from accounts.models import Household
from catalog.models import Category, Ingredient, RecipeIngredient
from planning.models import MealPlan, PlanState, PlanTemplate, ShoppingItem
from planning.services.batches import (
    ComputedBatch,
    Day,
    PlanValidationError,
    PlanView,
    compute_batches,
)
from planning.services.quantities import format_quantity

_STORED = Decimal("0.001")  # the three decimal places of a stored amount
_CATEGORY_RANK = {value: rank for rank, value in enumerate(Category.values)}
_NAME_MAX = ShoppingItem._meta.get_field("name").max_length


class ShoppingError(ValueError):
    """A shopping change that can't be made, such as a blank name or a zero amount."""


def _stored(amount: Decimal) -> Decimal:
    """Round to a stored amount; a positive amount never rounds to zero."""
    return max(amount.quantize(_STORED, rounding=ROUND_HALF_UP), _STORED)


@dataclass(frozen=True)
class Line:
    """One ingredient needed for one cook day, in the ingredient's stored unit."""

    cook_day: Day
    ingredient: Ingredient
    amount: Decimal

    @property
    def unit_dimension(self) -> str:
        return self.ingredient.unit_dimension

    @property
    def category(self) -> str:
        return self.ingredient.category


def _expand(batches: list[ComputedBatch]) -> list[Line]:
    """Each batch's own ingredient lines, summed per (cook day, ingredient). One query."""
    by_version: dict[int, list[RecipeIngredient]] = defaultdict(list)
    rows = RecipeIngredient.objects.filter(
        version_id__in={batch.recipe_version.pk for batch in batches},
        ingredient__shoppable=True,
    ).select_related("ingredient")
    for row in rows:
        by_version[row.version_id].append(row)

    totals: dict[tuple[Day, int], Decimal] = defaultdict(Decimal)
    ingredients: dict[int, Ingredient] = {}
    for batch in batches:
        share = batch.amount / batch.recipe_version.yield_amount
        for row in by_version.get(batch.recipe_version.pk, ()):
            totals[(batch.cook_day, row.ingredient_id)] += row.amount * share
            ingredients[row.ingredient_id] = row.ingredient

    lines = [
        Line(day, ingredients[ingredient_id], _stored(amount))
        for (day, ingredient_id), amount in totals.items()
    ]
    return sorted(lines, key=lambda line: (line.cook_day, *_sort_key(line.ingredient)))


def _sort_key(ingredient: Ingredient) -> tuple:
    return (
        _CATEGORY_RANK.get(ingredient.category, len(_CATEGORY_RANK)),
        ingredient.name,
        ingredient.pk,
    )


def compute_lines(view: PlanView) -> list[Line]:
    """A plan's shopping lines without saving anything. Meals with errors are left out."""
    batches, _errors = compute_batches(view)
    return _expand(batches)


def grocery_estimate(template: PlanTemplate) -> list[Line]:
    """Lines for a saved plan or draft, by relative cook day. Saves nothing and has no checks.

    Matches `rebuild_shopping` of the same plan placed once, with dates in place of relative days.
    """
    return compute_lines(PlanView.from_template(template))


def rebuild_shopping(plan: MealPlan) -> list[ShoppingItem]:
    """Recompute and save a dated plan's own shopping lines.

    Rows are kept by (plan, cook date, ingredient, unit dimension), so checks and edited amounts
    survive; lines the plan no longer needs are deleted, even if checked. A removed plan loses all
    its lines. Raises `PlanValidationError` and changes nothing if the plan has errors.
    """
    with transaction.atomic():
        plan = MealPlan.objects.select_for_update().get(pk=plan.pk)
        if plan.state == PlanState.REMOVED:
            plan.shopping_items.all().delete()
            return []
        batches, errors = compute_batches(PlanView.from_plan(plan))
        if errors:
            raise PlanValidationError(errors)

        existing = {
            (row.cook_date, row.ingredient_id, row.unit_dimension): row
            for row in plan.shopping_items.all()
        }
        items, new, changed = [], [], []
        for line in _expand(batches):
            row = existing.pop((line.cook_day, line.ingredient.pk, line.unit_dimension), None)
            if row is None:
                row = ShoppingItem(
                    household_id=plan.household_id,
                    plan=plan,
                    cook_date=line.cook_day,
                    ingredient=line.ingredient,
                    unit_dimension=line.unit_dimension,
                    category=line.category,
                    amount=line.amount,
                )
                new.append(row)
            elif row.amount != line.amount or row.category != line.category:
                row.amount, row.category = line.amount, line.category
                changed.append(row)
            items.append(row)

        if existing:
            ShoppingItem.objects.filter(pk__in=[row.pk for row in existing.values()]).delete()
        ShoppingItem.objects.bulk_create(new)
        ShoppingItem.objects.bulk_update(changed, ["amount", "category"])
        return items


@dataclass(frozen=True)
class MergedLine:
    """One ingredient on one cook date: every dated plan's line for it, in one unit dimension.

    `items` are the contributing ShoppingItem rows; pass `item_ids` to `set_item_checked` and
    `set_user_amount`.
    """

    ingredient: Ingredient
    unit_dimension: str
    category: str
    items: tuple[ShoppingItem, ...]

    @property
    def item_ids(self) -> list[int]:
        return [item.pk for item in self.items]

    @property
    def cook_date(self) -> datetime.date:
        """The batch cook date these lines share (lines only merge within one date)."""
        return self.items[0].cook_date

    @property
    def amount(self) -> Decimal:
        """The computed total."""
        return sum((item.amount for item in self.items), Decimal(0))

    @property
    def user_amount(self) -> Decimal | None:
        """The edited total, or None when no contributing line was edited."""
        if all(item.user_amount is None for item in self.items):
            return None
        return sum((_quantity(item) for item in self.items), Decimal(0))

    @property
    def quantity(self) -> Decimal:
        """What to buy: the edited total if there is one, else the computed total."""
        return sum((_quantity(item) for item in self.items), Decimal(0))

    @property
    def checked(self) -> bool:
        return all(item.checked for item in self.items)

    def format(self, units: str) -> str:
        return format_quantity(self.quantity, self.unit_dimension, units)


def _quantity(item: ShoppingItem) -> Decimal:
    return item.user_amount if item.user_amount is not None else item.amount


@dataclass(frozen=True)
class ShoppingList:
    """Merged lines for a date range grouped by category, plus the household's own items."""

    start: datetime.date
    end: datetime.date
    groups: tuple[tuple[str, tuple[MergedLine, ...]], ...]
    custom: tuple[ShoppingItem, ...]

    @property
    def lines(self) -> list[MergedLine]:
        return [line for _category, lines in self.groups for line in lines]


def household_shopping(
    household: Household,
    start: datetime.date,
    end: datetime.date,
    *,
    with_custom: bool = True,
) -> ShoppingList:
    """The household's list for batches cooked from `start` through `end`, in one query.

    The page calls this once per calendar week, from Monday (or today) through Sunday, and
    shows each cook date as its own section. Lines from every dated plan are merged by cook date,
    ingredient and unit dimension (docs: only lines with the same cook date merge), then grouped
    by category. Removed plans are left out. Household items are
    included when `with_custom` is set (the default week) until "Clear bought" removes them.
    """
    computed = Q(plan__isnull=False, cook_date__gte=start, cook_date__lte=end) & ~Q(
        plan__state=PlanState.REMOVED
    )
    query = computed | Q(plan__isnull=True) if with_custom else computed
    rows = (
        ShoppingItem.objects.filter(query, household=household)
        .select_related("ingredient")
        .order_by("id")
    )

    merged: dict[tuple, list[ShoppingItem]] = defaultdict(list)
    custom = []
    for row in rows:
        if row.plan_id is None:
            custom.append(row)
        else:
            merged[(row.cook_date, row.ingredient_id, row.unit_dimension)].append(row)

    by_category: dict[str, list[MergedLine]] = defaultdict(list)
    for (_cook_date, _ingredient_id, dimension), items in merged.items():
        ingredient = items[0].ingredient
        line = MergedLine(ingredient, dimension, ingredient.category, tuple(items))
        by_category[line.category].append(line)

    groups = tuple(
        (category, tuple(sorted(lines, key=lambda line: _sort_key(line.ingredient))))
        for category, lines in sorted(
            by_category.items(),
            key=lambda pair: _CATEGORY_RANK.get(pair[0], len(_CATEGORY_RANK)),
        )
    )
    return ShoppingList(start=start, end=end, groups=groups, custom=tuple(custom))


def _items(household: Household, item_ids: Iterable[int]):
    """The household's items with these ids, locked. Raises DoesNotExist unless all are found."""
    ids = set(item_ids)
    if not ids:
        raise ShoppingItem.DoesNotExist("No shopping items given.")
    rows = list(
        ShoppingItem.objects.select_for_update()
        .filter(household=household, pk__in=ids)
        .order_by("id")
    )
    if len(rows) != len(ids):
        raise ShoppingItem.DoesNotExist("Shopping item not found.")
    return rows


def set_item_checked(household: Household, item_ids: Iterable[int], checked: bool) -> int:
    """Check or uncheck a merged line's contributing items (or one household item).

    Changes nothing and raises `ShoppingItem.DoesNotExist` if any id isn't the household's.
    """
    with transaction.atomic():
        rows = _items(household, item_ids)
        return ShoppingItem.objects.filter(pk__in=[row.pk for row in rows]).update(checked=checked)


def _amount(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ShoppingError(f"Not an amount: {value!r}") from exc
    if not amount.is_finite() or amount <= 0:
        raise ShoppingError("Enter an amount greater than zero.")
    return amount.quantize(_STORED, rounding=ROUND_HALF_UP)


def set_user_amount(
    household: Household, item_ids: Iterable[int], amount: object | None
) -> list[ShoppingItem]:
    """Edit a merged line's amount, or clear the edit with `amount=None`.

    The new total is divided among the contributing lines in proportion to their computed
    amounts (one line just takes it), in the line's stored unit. A household item takes the
    amount as is.
    """
    with transaction.atomic():
        rows = _items(household, item_ids)
        if amount is None:
            for row in rows:
                row.user_amount = None
        else:
            total = _amount(amount)
            if any(row.plan_id is None for row in rows):
                if len(rows) > 1:
                    raise ShoppingError("Edit a household item on its own.")
                rows[0].user_amount = total
            else:
                _split(rows, total)
        ShoppingItem.objects.bulk_update(rows, ["user_amount"])
        return rows


def _split(rows: list[ShoppingItem], total: Decimal) -> None:
    """Share `total` by computed amount; the largest line takes the rounding remainder."""
    computed = sum((row.amount for row in rows), Decimal(0))
    shares = [
        (total * row.amount / computed).quantize(_STORED, rounding=ROUND_HALF_UP) for row in rows
    ]
    largest = max(range(len(rows)), key=lambda i: rows[i].amount)
    shares[largest] += total - sum(shares)
    if any(share <= 0 for share in shares):
        raise ShoppingError("That amount is too small to split across these lines.")
    for row, share in zip(rows, shares, strict=True):
        row.user_amount = share


def add_custom_item(
    household: Household, name: str, amount: object | None = None, checked: bool = False
) -> ShoppingItem:
    """Add a household item (no plan). It shows on the default week until "Clear bought".

    `checked` puts a removed item back as it was (the Remove toast's Undo).
    """
    name = (name or "").strip()
    if not name:
        raise ShoppingError("Enter an item name.")
    if len(name) > _NAME_MAX:
        raise ShoppingError(f"Keep the name under {_NAME_MAX + 1} characters.")
    return ShoppingItem.objects.create(
        household=household,
        name=name,
        user_amount=None if amount is None else _amount(amount),
        checked=checked,
    )


def remove_custom_item(household: Household, item_id: int) -> ShoppingItem:
    """Delete one household item and return it unsaved, so Undo can add it back.

    Raises `ShoppingItem.DoesNotExist` for a plan's line or another household's item.
    """
    row = ShoppingItem.objects.get(household=household, plan__isnull=True, pk=item_id)
    row.delete()
    return row


def clear_bought(household: Household) -> int:
    """Delete the household's checked items. Computed lines stay; they belong to their plans."""
    deleted, _ = ShoppingItem.objects.filter(
        household=household, plan__isnull=True, checked=True
    ).delete()
    return deleted
