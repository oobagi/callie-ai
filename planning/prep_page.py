"""What the Prep page (#39) shows for one day: steps, totals, equipment, storage, and warnings.

Everything comes from the prep and warnings services (#54, #55); this module only arranges it.
A day's steps are the household's dated plans' prep tasks on that date: cook steps and thaw
steps. Checks are saved on `PrepTask` rows, so they survive logout and restart.
"""

from __future__ import annotations

import datetime
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache

from django.contrib.staticfiles import finders

from catalog.models import OwnedEquipment, RecipeIngredient, RecipeKind
from planning.models import MealPlan, MealSlot, PlanState, PrepKind
from planning.services.batches import ComputedBatch, PlanValidationError, PlanView, ViewMeal
from planning.services.prep import PrepItem, compute_prep, frozen_meals, rebuild_prep
from planning.services.quantities import METRIC, format_quantity
from planning.services.warnings import FRIDGE_LIFE, plan_warnings

DIMENSION_FOR_UNIT = {"g": "mass", "mL": "volume", "count": "count"}
SLOT_RANK = {slot: rank for rank, slot in enumerate(MealSlot.values)}
# A plan reaches back at most this far: its last day can still have a thaw the day before.
_LOOKBACK = datetime.timedelta(days=31)


def day_label(day: datetime.date) -> str:
    """'Sun, Nov 22'."""
    return f"{day:%a, %b} {day.day}"


def duration(minutes: int) -> str:
    """'55m', '1h', '1h 50m'. Prep Summary's short form."""
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest}m"
    return f"{hours}h {rest}m" if rest else f"{hours}h"


@dataclass(frozen=True)
class Tip:
    """An ingredient word in a step and the amount this batch uses (Penpot "Ingredient Tip")."""

    name: str
    amount: str


@dataclass(frozen=True)
class Segment:
    """A run of step text; `tip` marks an ingredient word."""

    text: str
    tip: Tip | None = None


@dataclass(frozen=True)
class Portion:
    label: str
    amount: str


@dataclass
class Row:
    """One checkable step on the page."""

    item: PrepItem
    title: str
    segments: list[Segment]
    time: str
    portions: list[Portion] = field(default_factory=list)

    @property
    def task(self):
        return self.item.task

    @property
    def checked(self) -> bool:
        return self.item.checked

    @property
    def is_thaw(self) -> bool:
        return self.item.kind == PrepKind.THAW

    @property
    def key(self) -> str:
        """A page-unique id for this row's popovers, even before its task exists."""
        if self.task is not None:
            return f"task-{self.task.pk}"
        if self.item.step is not None:
            return f"step-{self.item.step.pk}"
        meal = self.item.meal
        return f"thaw-{meal.day:%Y%m%d}-{meal.slot}-{meal.slot_index}"


@dataclass(frozen=True)
class EquipmentTile:
    equipment: object
    image: str
    owned: bool


@dataclass(frozen=True)
class StorageRow:
    title: str
    fridge_days: int
    can_freeze: bool


@dataclass
class PrepPage:
    date: datetime.date | None
    rows: list[Row] = field(default_factory=list)
    equipment: list[EquipmentTile] = field(default_factory=list)
    storage: list[StorageRow] = field(default_factory=list)
    sources: list[tuple[str, str]] = field(default_factory=list)
    warnings: list = field(default_factory=list)
    active_min: int = 0
    hands_off_min: int = 0
    fridge_count: int = 0
    frozen_count: int = 0

    @property
    def label(self) -> str:
        return day_label(self.date) if self.date else ""

    @property
    def total(self) -> int:
        return len(self.rows)

    @property
    def done_count(self) -> int:
        return sum(row.checked for row in self.rows)

    @property
    def done(self) -> bool:
        return bool(self.rows) and self.done_count == self.total

    @property
    def percent(self) -> int:
        return round(100 * self.done_count / self.total) if self.total else 0

    @property
    def active(self) -> str:
        return duration(self.active_min)

    @property
    def hands_off(self) -> str:
        return duration(self.hands_off_min)

    @property
    def done_note(self) -> str:
        """'6 meals in the fridge, 2 frozen.'"""
        if not self.fridge_count and not self.frozen_count:
            return "Everything's put away."
        parts = []
        if self.fridge_count:
            word = "meal" if self.fridge_count == 1 else "meals"
            parts.append(f"{self.fridge_count} {word} in the fridge")
        if self.frozen_count:
            if parts:
                parts.append(f"{self.frozen_count} frozen")
            else:
                word = "meal" if self.frozen_count == 1 else "meals"
                parts.append(f"{self.frozen_count} {word} frozen")
        return ", ".join(parts) + "."


# ---------- Which plans and days ----------


def _plans(household, start: datetime.date, end: datetime.date) -> list[MealPlan]:
    """Dated plans that can have prep between `start` and `end`: a plan's thaws fall on the day
    before its first meal at the earliest."""
    plans = (
        MealPlan.objects.filter(
            household=household,
            start_date__lte=end + datetime.timedelta(days=1),
            start_date__gte=start - _LOOKBACK,
        )
        .exclude(state=PlanState.REMOVED)
        .order_by("start_date", "pk")
    )
    return [p for p in plans if p.start_date + datetime.timedelta(days=p.days) > start]


def _prep_days(plan: MealPlan) -> dict:
    """The plan's prep days with its saved tasks. A plan whose tasks were never written (loaded
    from a fixture, say) gets them now; `rebuild_prep` keeps any existing checks."""
    days = compute_prep(PlanView.from_plan(plan))
    if any(item.task is None for day in days.values() for item in day.tasks):
        try:
            days = rebuild_prep(plan)
        except PlanValidationError:
            pass  # the plan has errors; its steps show but can't be checked
    return days


def next_prep_date(household, today: datetime.date) -> datetime.date | None:
    """Today when it has prep, else the next date that does."""
    dates = set()
    for plan in _plans(household, today, today + datetime.timedelta(days=366)):
        dates.update(day for day in compute_prep(PlanView.from_plan(plan)) if day >= today)
    return min(dates, default=None)


# ---------- Building the page ----------


def _meal_label(meal: ViewMeal) -> str:
    return f"{meal.day:%a} {meal.slot}"


def _amount(amount: Decimal, unit: str, units: str) -> str:
    return format_quantity(amount, DIMENSION_FOR_UNIT.get(unit, "count"), units)


def _batch_amount(batch: ComputedBatch, amount: Decimal, units: str) -> str:
    """A batch's output: servings for dishes and snacks, a quantity for components."""
    version = batch.recipe_version
    if version.recipe.kind != RecipeKind.COMPONENT and version.yield_unit == "count":
        number = amount.quantize(Decimal("0.1")).normalize()
        return f"{number:f} serving{'' if number == 1 else 's'}"
    return _amount(amount, version.yield_unit, units)


def meal_portions(batch: ComputedBatch, scale: Decimal = Decimal(1)) -> dict[ViewMeal, Decimal]:
    """Each meal a batch feeds, directly or through the batches it goes into, with how much of
    this batch reaches it, in this batch's yield unit."""
    portions: dict[ViewMeal, Decimal] = defaultdict(Decimal)
    for allocation in batch.allocations:
        if allocation.meal is not None:
            portions[allocation.meal] += allocation.amount * scale
        elif allocation.consumer is not None and allocation.consumer.amount:
            share = scale * allocation.amount / allocation.consumer.amount
            for meal, amount in meal_portions(allocation.consumer, share).items():
                portions[meal] += amount
    return portions


def _ingredient_lines(batches) -> dict[int, list[RecipeIngredient]]:
    rows = RecipeIngredient.objects.filter(
        version_id__in={batch.recipe_version.pk for batch in batches}
    ).select_related("ingredient")
    lines = defaultdict(list)
    for row in rows:
        lines[row.version_id].append(row)
    return lines


def _names(line: RecipeIngredient) -> list[str]:
    return [name for name in [line.ingredient.name, *line.ingredient.aliases] if name.strip()]


def highlight(text: str, tips: dict[str, Tip]) -> list[Segment]:
    """Split step text so each ingredient's first mention carries its tip. `tips` maps lowercase
    names to tips; plurals ("tomatoes") match too."""
    if not tips:
        return [Segment(text)]
    names = sorted(tips, key=len, reverse=True)
    pattern = re.compile(
        r"(?<!\w)(" + "|".join(re.escape(name) for name in names) + r")(?:e?s)?(?!\w)",
        re.IGNORECASE,
    )
    segments, start, seen = [], 0, set()
    for match in pattern.finditer(text):
        tip = tips[match.group(1).lower()]
        if tip in seen:
            continue
        seen.add(tip)
        if match.start() > start:
            segments.append(Segment(text[start : match.start()]))
        segments.append(Segment(match.group(0), tip))
        start = match.end()
    if start < len(text):
        segments.append(Segment(text[start:]))
    return segments


def _tips(batch: ComputedBatch, lines: list[RecipeIngredient], units: str) -> dict[str, Tip]:
    share = batch.amount / batch.recipe_version.yield_amount
    tips = {}
    for line in lines:
        tip = Tip(
            line.ingredient.name,
            format_quantity(line.amount * share, line.ingredient.unit_dimension, units),
        )
        for name in _names(line):
            tips.setdefault(name.lower(), tip)
    return tips


def _time(item: PrepItem) -> str:
    if item.kind == PrepKind.THAW:
        return "Overnight"
    if item.hands_off_min:
        return f"{item.active_min} + {item.hands_off_min} min"
    return f"{item.active_min} min"


@lru_cache(maxsize=64)
def _equipment_image(slug: str) -> str:
    path = f"img/equipment/{slug}.png"
    return path if finders.find(path) else ""


def equipment_tiles(batches, household) -> list[EquipmentTile]:
    """Every piece of equipment the batches use (components included), with whether the
    household has it. Sorted by name. The Prep page and the plan page share it."""
    seen = {}
    for batch in batches:
        for equipment in batch.recipe_version.equipment.all():
            seen.setdefault(equipment.pk, equipment)
    owned = set(
        OwnedEquipment.objects.filter(household=household, equipment_id__in=seen).values_list(
            "equipment_id", flat=True
        )
    )
    return [
        EquipmentTile(e, _equipment_image(e.slug), e.pk in owned)
        for e in sorted(seen.values(), key=lambda e: e.name)
    ]


def build_page(household, date: datetime.date, units: str = METRIC) -> PrepPage:
    """The Prep page for one date. Rows keep the services' order, plan by plan."""
    page = PrepPage(date=date)
    items: list[PrepItem] = []
    plans = []
    for plan in _plans(household, date, date):
        day = _prep_days(plan).get(date)
        if day and day.tasks:
            items += day.tasks
            plans.append(plan)
    if not items:
        return page

    cook_batches = list({id(i.batch): i.batch for i in items if i.kind == PrepKind.STEP}.values())
    lines = _ingredient_lines(cook_batches)
    first_step = {}
    for item in items:
        if item.kind == PrepKind.STEP:
            first_step.setdefault(id(item.batch), item)

    for item in items:
        batch = item.batch
        if item.kind == PrepKind.THAW:
            title = f"Thaw {item.meal.recipe_version.title.lower()} in the fridge"
            row = Row(item, title, [], _time(item))
            row.portions = [Portion(_meal_label(item.meal), "")]
        else:
            title = batch.recipe_version.title
            tips = _tips(batch, lines.get(batch.recipe_version.pk, []), units)
            row = Row(item, title, highlight(item.step.text, tips), _time(item))
            if first_step[id(batch)] is item:
                row.title = f"{title} ({_batch_amount(batch, batch.amount, units)})"
                portions = meal_portions(batch)
                row.portions = [
                    Portion(
                        f"{_meal_label(meal)}, {meal.recipe_version.title}",
                        _batch_amount(batch, amount, units),
                    )
                    for meal, amount in sorted(
                        portions.items(),
                        key=lambda p: (p[0].day, SLOT_RANK.get(p[0].slot, 9), p[0].slot_index),
                    )
                ]
        page.rows.append(row)
        page.active_min += item.active_min
        page.hands_off_min += item.hands_off_min

    # You'll need: every piece of equipment the day's cooking uses.
    page.equipment = equipment_tiles(cook_batches, household)

    # Storage: each recipe cooked today, once.
    titles = set()
    for batch in cook_batches:
        version = batch.recipe_version
        if version.title in titles:
            continue
        titles.add(version.title)
        rule = version.storage_rule
        page.storage.append(StorageRow(version.title, rule.fridge_days, rule.can_freeze))
        for source in rule.sources.all():
            # "FoodSafety.gov: Cold Food Storage Chart" shows as "FoodSafety.gov".
            entry = (source.title.split(":")[0].strip(), source.url)
            if entry not in page.sources:
                page.sources.append(entry)

    # Where the day's meals end up, and food-safety warnings for them.
    frozen = frozen_meals(cook_batches)
    fed = {meal: meal in frozen for batch in cook_batches for meal in meal_portions(batch)}
    meal_ids = {meal.row.pk for meal in fed if meal.row is not None}
    for plan in plans:
        page.warnings += [
            warning
            for warning in plan_warnings(plan)
            if warning.kind == FRIDGE_LIFE and warning.target_id in meal_ids
        ]
    page.frozen_count = sum(fed.values())
    page.fridge_count = len(fed) - page.frozen_count
    return page
