"""Servings, cooking batches, and allocations (docs/data.md#components).

A plan is read through `PlanView`, so one calculation serves dated plans (cook dates) and saved
plans and drafts (relative days 0-6). Each meal draws from the latest cook day on or before it.
Each recipe version gets one batch per cook day, sized from what it supplies: the meals it feeds
and the downstream batches that need it as a component. Every line is for one batch of the
recipe's stated yield (docs/recipes.md#seed-format), so a batch needs `amount / yield` times each
component line.

`compute_batches` saves nothing. `rebuild_batches` writes a dated plan's batches and allocations,
keeping batch rows by (plan, recipe version, cook date) so their prep progress survives.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from accounts.models import HouseholdMember
from catalog.models import RecipeKind, RecipeVersion
from planning.models import (
    CookingBatch,
    Meal,
    MealAllocation,
    MealPlan,
    PlanTemplate,
    TemplateMeal,
)
from planning.services.graph import GraphValidationError, load_graph

type Day = datetime.date | int

# PlanError codes. Component graph problems keep their GraphError code (planning.services.graph).
NO_COOK_DAY = "no_cook_day"
NO_SERVINGS = "no_servings"
FOREIGN_EATER = "foreign_eater"
FOREIGN_VERSION = "foreign_version"
UNSEALED_VERSION = "unsealed_version"
NO_SERVING_AMOUNT = "no_serving_amount"

_STORED = Decimal("0.001")  # the three decimal places of a stored amount


@dataclass(frozen=True)
class PlanError:
    """One reason a plan can't be cooked as it stands. `meal` is the view meal at fault."""

    code: str
    message: str
    meal: ViewMeal | None = None
    version_id: int | None = None


class PlanValidationError(ValueError):
    """Raised by `rebuild_batches` when the plan has errors. `errors` lists them."""

    def __init__(self, errors: list[PlanError]):
        self.errors = errors
        super().__init__("; ".join(error.message for error in errors))


@dataclass(frozen=True, eq=False)
class ViewMeal:
    """A meal as the calculation sees it. `day` is a date, or a relative day for saved plans.

    `row` is the Meal or TemplateMeal it came from, if any.
    """

    recipe_version: RecipeVersion
    day: Day
    slot: str
    eaters: tuple[HouseholdMember, ...]
    servings_override: Decimal | None = None
    slot_index: int = 0
    row: Meal | TemplateMeal | None = None

    @property
    def servings(self) -> Decimal:
        """The sum of the eaters' portion sizes, unless overridden (docs/data.md#portions)."""
        if self.servings_override is not None:
            return Decimal(self.servings_override)
        return sum((Decimal(eater.portion_size) for eater in self.eaters), Decimal(0))

    @property
    def output(self) -> Decimal:
        """What the meal takes from its batch, in the recipe's yield unit.

        Dishes and snacks yield servings. A component served alone takes its `serving_amount`
        per serving.
        """
        version = self.recipe_version
        if version.recipe.kind == RecipeKind.COMPONENT:
            return self.servings * version.serving_amount
        return self.servings


@dataclass(frozen=True)
class PlanView:
    """A dated plan, saved plan, or draft, reduced to what batching needs.

    Dated plans use dates for `cook_days` and meal days; saved plans and drafts use relative days.
    `plan` is the MealPlan or PlanTemplate it came from, if any.
    """

    household_id: int
    cook_days: tuple[Day, ...]
    meals: tuple[ViewMeal, ...]
    plan: MealPlan | PlanTemplate | None = None

    @classmethod
    def of(cls, plan: MealPlan | PlanTemplate) -> PlanView:
        if isinstance(plan, PlanTemplate):
            return cls.from_template(plan)
        return cls.from_plan(plan)

    @classmethod
    def from_plan(cls, plan: MealPlan) -> PlanView:
        return cls._build(plan, plan.cook_dates, plan.meals, day=lambda meal: meal.date)

    @classmethod
    def from_template(cls, template: PlanTemplate) -> PlanView:
        return cls._build(template, template.cook_days, template.meals, day=lambda meal: meal.day)

    @classmethod
    def _build(cls, plan, cook_days, meals, day) -> PlanView:
        if "meals" in getattr(plan, "_prefetched_objects_cache", {}):
            rows = meals.all()  # the caller prefetched the meals, their recipes, and eaters
        else:
            rows = meals.select_related("recipe_version__recipe").prefetch_related("eaters")
        return cls(
            household_id=plan.household_id,
            cook_days=tuple(sorted(cook_days)),
            meals=tuple(
                ViewMeal(
                    recipe_version=row.recipe_version,
                    day=day(row),
                    slot=row.slot,
                    slot_index=row.slot_index,
                    eaters=tuple(row.eaters.all()),
                    servings_override=row.servings_override,
                    row=row,
                )
                for row in rows
            ),
            plan=plan,
        )

    def draw_day(self, day: Day) -> Day | None:
        """The latest cook day on or before `day`, or None."""
        return max((cook for cook in self.cook_days if cook <= day), default=None)


@dataclass(frozen=True, eq=False)
class ComputedAllocation:
    """Output of a batch taken by one meal or one downstream batch, in the batch's yield unit.

    `amount` is already rounded to a stored amount, so a batch's allocations sum to its amount.
    """

    amount: Decimal
    meal: ViewMeal | None = None
    consumer: ComputedBatch | None = None


@dataclass(eq=False)
class ComputedBatch:
    """One recipe version cooked on one cook day. `allocations` are what it supplies."""

    recipe_version: RecipeVersion
    cook_day: Day
    allocations: list[ComputedAllocation] = field(default_factory=list)

    @property
    def amount(self) -> Decimal:
        """Everything the batch supplies, in its yield unit."""
        return sum((allocation.amount for allocation in self.allocations), Decimal(0))


def _day_label(day: Day) -> str:
    if isinstance(day, datetime.date):
        return f"{day:%a %b} {day.day}"
    return f"Day {day + 1}"


def _meal_errors(view: PlanView, meal: ViewMeal) -> list[PlanError]:
    version = meal.recipe_version
    where = f"{_day_label(meal.day)} {meal.slot}"
    # Name nothing that belongs to another household.
    if version.household_id not in (None, view.household_id):
        return [PlanError(FOREIGN_VERSION, f"{where} uses a recipe from another household.", meal)]
    errors = []
    if not version.sealed:
        errors.append(
            PlanError(
                UNSEALED_VERSION,
                f"{where}: {version.title} isn't finished yet.",
                meal,
                version.pk,
            )
        )
    if any(eater.household_id != view.household_id for eater in meal.eaters):
        errors.append(
            PlanError(FOREIGN_EATER, f"{where} has an eater from another household.", meal)
        )
    elif meal.servings <= 0:
        errors.append(PlanError(NO_SERVINGS, f"{where}: {version.title} has no eaters.", meal))
    if version.recipe.kind == RecipeKind.COMPONENT and version.serving_amount is None:
        errors.append(
            PlanError(
                NO_SERVING_AMOUNT,
                f"{where}: {version.title} has no serving size, so it can't be served alone.",
                meal,
                version.pk,
            )
        )
    if view.draw_day(meal.day) is None:
        errors.append(
            PlanError(
                NO_COOK_DAY,
                f"{where}: {version.title} comes before the first cook day.",
                meal,
                version.pk,
            )
        )
    return errors


def compute_batches(view: PlanView) -> tuple[list[ComputedBatch], list[PlanError]]:
    """Work out the plan's batches and allocations without saving anything.

    Returns the batches, ordered by cook day with components first, and the plan's errors.
    Meals with errors are left out; a broken component graph leaves out every batch. Amounts are
    rounded to stored amounts as they are made, and a batch's amount is the sum of its
    allocations.
    """
    errors: list[PlanError] = []
    drawn: list[tuple[ViewMeal, Day]] = []
    for meal in view.meals:
        problems = _meal_errors(view, meal)
        errors += problems
        if not problems:
            drawn.append((meal, view.draw_day(meal.day)))

    try:
        graph = load_graph((meal.recipe_version for meal, _ in drawn), view.household_id)
    except GraphValidationError as exc:
        errors += [PlanError(e.code, e.message, version_id=e.version_id) for e in exc.errors]
        return [], errors

    batches: dict[tuple[int, Day], ComputedBatch] = {}
    by_version: dict[int, list[ComputedBatch]] = defaultdict(list)

    def batch(version: RecipeVersion, day: Day) -> ComputedBatch:
        key = (version.pk, day)
        if key not in batches:
            batches[key] = ComputedBatch(version, day)
            by_version[version.pk].append(batches[key])
        return batches[key]

    for meal, day in drawn:
        batch(meal.recipe_version, day).allocations.append(
            ComputedAllocation(_stored(meal.output), meal=meal)
        )

    # Parents first, so each batch is complete before its components are sized from it. A
    # downstream batch draws from component batches on its own cook day.
    # A recipe may list one component twice; it still takes one allocation from that batch.
    for version_id in reversed(graph.order):
        version = graph.versions[version_id]
        needs: dict[int, Decimal] = defaultdict(Decimal)
        for line in graph.components.get(version_id, ()):
            needs[line.child_id] += line.amount
        for parent in by_version.get(version_id, ()):
            share = parent.amount / version.yield_amount
            for child_id, amount in needs.items():
                batch(graph.versions[child_id], parent.cook_day).allocations.append(
                    ComputedAllocation(_stored(amount * share), consumer=parent)
                )

    rank = {version_id: index for index, version_id in enumerate(graph.order)}
    ordered = sorted(
        batches.values(),
        key=lambda b: (b.cook_day, rank[b.recipe_version.pk], b.recipe_version.pk),
    )
    return ordered, errors


def _stored(amount: Decimal) -> Decimal:
    """Round to a stored amount; a positive amount never rounds to zero."""
    return max(amount.quantize(_STORED, rounding=ROUND_HALF_UP), _STORED)


def rebuild_batches(plan: MealPlan) -> list[CookingBatch]:
    """Recompute and save a dated plan's batches and allocations.

    Batch rows are kept by (plan, recipe version, cook date), so prep tasks and state survive;
    batches the plan no longer needs are deleted, and allocations are rewritten. Raises
    `PlanValidationError` and changes nothing if the plan has errors.
    """
    with transaction.atomic():
        plan = MealPlan.objects.select_for_update().get(pk=plan.pk)
        computed, errors = compute_batches(PlanView.from_plan(plan))
        if errors:
            raise PlanValidationError(errors)

        existing = {(row.recipe_version_id, row.cook_date): row for row in plan.batches.all()}
        rows: dict[ComputedBatch, CookingBatch] = {}
        new, changed = [], []
        for item in computed:
            amount = item.amount
            row = existing.pop((item.recipe_version.pk, item.cook_day), None)
            if row is None:
                row = CookingBatch(
                    plan=plan,
                    recipe_version=item.recipe_version,
                    cook_date=item.cook_day,
                    amount=amount,
                )
                new.append(row)
            elif row.amount != amount:
                row.amount = amount
                changed.append(row)
            rows[item] = row

        MealAllocation.objects.filter(batch__plan=plan).delete()
        if existing:
            CookingBatch.objects.filter(pk__in=[row.pk for row in existing.values()]).delete()
        CookingBatch.objects.bulk_create(new)
        CookingBatch.objects.bulk_update(changed, ["amount"])
        MealAllocation.objects.bulk_create(
            MealAllocation(
                batch=rows[item],
                meal=allocation.meal.row if allocation.meal else None,
                consumer_batch=rows[allocation.consumer] if allocation.consumer else None,
                amount=allocation.amount,
            )
            for item in computed
            for allocation in item.allocations
        )
        return [rows[item] for item in computed]
