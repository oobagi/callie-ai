"""Prep tasks, their order, day time totals, and automatic freezing (docs/prep.md).

Prep is grouped by day. A cook day lists each batch's recipe steps, batch by batch in the order
`compute_batches` gives (components before the dishes they feed), and each batch's steps after the
steps they depend on. So shared work like one pot of rice appears once, before the bowls it feeds.

Freezing (docs/prep.md#storage-guidance): a meal is frozen when the days from its batch's cook day
to the meal are more than its storage rule's fridge days and the rule has freezer days. A frozen
meal gets a thaw task on the day before it, which can be a day with no cooking. Freezer days still
apply: a meal past them is frozen anyway, and #55 warns about it.

`compute_prep` saves nothing, for saved plans, drafts, and previews. `rebuild_prep` writes a dated
plan's batches, frozen flags, and prep tasks. Tasks keep their rows by (batch, step) and
(batch, meal), so checks survive. A batch's state follows its checked step tasks.
"""

from __future__ import annotations

import datetime
import heapq
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from django.db import transaction
from django.http import Http404

from accounts.scoping import Action, acting_household_id
from catalog.models import PrepStep, StorageRule
from planning.models import BatchState, CookingBatch, Meal, MealPlan, PrepKind, PrepTask
from planning.services.batches import (
    ComputedBatch,
    Day,
    PlanView,
    ViewMeal,
    compute_batches,
    rebuild_batches,
)


@dataclass(frozen=True, eq=False)
class PrepItem:
    """One task on a prep day: a recipe step of `batch`, or thawing `meal` from `batch`.

    `task` is the saved PrepTask when there is one (dated plans only).
    """

    kind: str
    batch: ComputedBatch
    day: Day
    step: PrepStep | None = None
    meal: ViewMeal | None = None
    task: PrepTask | None = None

    @property
    def active_min(self) -> int:
        return self.step.active_minutes if self.step else 0

    @property
    def hands_off_min(self) -> int:
        return self.step.hands_off_minutes if self.step else 0

    @property
    def checked(self) -> bool:
        return self.task is not None and self.task.checked


@dataclass
class PrepDay:
    """One day's ordered tasks and their total active and hands-off minutes."""

    tasks: list[PrepItem] = field(default_factory=list)

    @property
    def active_min(self) -> int:
        return sum(item.active_min for item in self.tasks)

    @property
    def hands_off_min(self) -> int:
        return sum(item.hands_off_min for item in self.tasks)


def _days_between(start: Day, end: Day) -> int:
    gap = end - start
    return gap.days if isinstance(gap, datetime.timedelta) else gap


def _day_before(day: Day) -> Day:
    return day - datetime.timedelta(days=1) if isinstance(day, datetime.date) else day - 1


def _fed_meals(batches: Iterable[ComputedBatch]) -> list[tuple[ViewMeal, ComputedBatch]]:
    return [
        (allocation.meal, batch)
        for batch in batches
        for allocation in batch.allocations
        if allocation.meal is not None
    ]


def frozen_meals(batches: list[ComputedBatch]) -> dict[ViewMeal, ComputedBatch]:
    """The meals to freeze after cooking, each with the batch that feeds it.

    Uses the meal's own recipe storage rule: its batch is what sits in the fridge.
    """
    fed = _fed_meals(batches)
    rules = StorageRule.objects.in_bulk({meal.recipe_version.storage_rule_id for meal, _ in fed})
    frozen = {}
    for meal, batch in fed:
        rule = rules[meal.recipe_version.storage_rule_id]
        if rule.can_freeze and _days_between(batch.cook_day, meal.day) > rule.fridge_days:
            frozen[meal] = batch
    return frozen


def _step_order(steps: list[PrepStep]) -> list[PrepStep]:
    """Steps after the steps they depend on; otherwise by position."""
    by_id = {step.pk: step for step in steps}
    waiting = {step.pk: {a.pk for a in step.after.all()} & by_id.keys() for step in steps}
    dependents = defaultdict(list)
    for step_id, needs in waiting.items():
        for need in needs:
            dependents[need].append(step_id)
    ready = [(by_id[pk].position, pk) for pk, needs in waiting.items() if not needs]
    heapq.heapify(ready)
    order = []
    while ready:
        _, pk = heapq.heappop(ready)
        order.append(by_id[pk])
        for dependent in dependents[pk]:
            waiting[dependent].discard(pk)
            if not waiting[dependent]:
                heapq.heappush(ready, (by_id[dependent].position, dependent))
    # Seeds are validated acyclic; keep any leftover steps rather than drop them.
    seen = {step.pk for step in order}
    return order + sorted((s for s in steps if s.pk not in seen), key=lambda s: s.position)


def _steps_by_version(batches: list[ComputedBatch]) -> dict[int, list[PrepStep]]:
    versions = {batch.recipe_version.pk for batch in batches}
    steps = defaultdict(list)
    for step in PrepStep.objects.filter(version_id__in=versions).prefetch_related("after"):
        steps[step.version_id].append(step)
    return {version: _step_order(rows) for version, rows in steps.items()}


def _items(batches: list[ComputedBatch], frozen: dict[ViewMeal, ComputedBatch]) -> list[PrepItem]:
    """Every task in order: by day, thaws first, then each batch's steps in batch order."""
    steps = _steps_by_version(batches)
    by_day: dict[Day, list[PrepItem]] = defaultdict(list)
    thaws = sorted(frozen.items(), key=lambda pair: (pair[0].day, pair[0].slot, pair[0].slot_index))
    for meal, batch in thaws:
        day = _day_before(meal.day)
        by_day[day].append(PrepItem(PrepKind.THAW, batch, day, meal=meal))
    for batch in batches:
        for step in steps.get(batch.recipe_version.pk, ()):
            by_day[batch.cook_day].append(PrepItem(PrepKind.STEP, batch, batch.cook_day, step=step))
    return [item for day in sorted(by_day) for item in by_day[day]]


def _group(items: list[PrepItem]) -> dict[Day, PrepDay]:
    days: dict[Day, PrepDay] = {}
    for item in items:
        days.setdefault(item.day, PrepDay()).tasks.append(item)
    return days


def _key(kind: str, version_id: int, cook_date: datetime.date, target_id: int) -> tuple:
    return (kind, version_id, cook_date, target_id)


def _item_key(item: PrepItem) -> tuple:
    target = item.step.pk if item.step else item.meal.row.pk
    return _key(item.kind, item.batch.recipe_version.pk, item.batch.cook_day, target)


def _task_key(task: PrepTask) -> tuple:
    batch = task.batch
    target = task.step_id if task.kind == PrepKind.STEP else task.meal_id
    return _key(task.kind, batch.recipe_version_id, batch.cook_date, target)


def _with_tasks(items: list[PrepItem], tasks: Iterable[PrepTask]) -> list[PrepItem]:
    saved = {_task_key(task): task for task in tasks}
    return [
        PrepItem(item.kind, item.batch, item.day, item.step, item.meal, saved.get(_item_key(item)))
        for item in items
    ]


def compute_prep(view: PlanView) -> dict[Day, PrepDay]:
    """Prep days for any plan view, saving nothing. Keys are dates, or relative days.

    Meals with plan errors are left out, as in `compute_batches`. For a saved dated plan, items
    carry the saved tasks that match them, so their checks show.
    """
    batches, _ = compute_batches(view)
    items = _items(batches, frozen_meals(batches))
    if isinstance(view.plan, MealPlan) and view.plan.pk is not None:
        saved = PrepTask.objects.filter(batch__plan=view.plan).select_related("batch")
        items = _with_tasks(items, saved)
    return _group(items)


def batch_state(checks: list[bool]) -> str:
    """A batch's state from its step tasks' checks (docs/data.md#lifecycle-and-deletion)."""
    if checks and all(checks):
        return BatchState.DONE
    if any(checks):
        return BatchState.IN_PROGRESS
    return BatchState.NOT_STARTED


def rebuild_prep(plan: MealPlan) -> dict[datetime.date, PrepDay]:
    """Rebuild a dated plan's batches, frozen flags, and prep tasks, and return its prep days.

    Keys are every date with a task: cook dates and thaw-only dates. Tasks the plan no longer
    needs are deleted; kept tasks keep their checks. Raises `PlanValidationError` and changes
    nothing if the plan has errors.
    """
    with transaction.atomic():
        rebuild_batches(plan)  # locks the plan row
        plan = MealPlan.objects.get(pk=plan.pk)
        view = PlanView.from_plan(plan)
        batches, _ = compute_batches(view)
        frozen = frozen_meals(batches)

        meals = []
        for meal in view.meals:
            is_frozen = meal in frozen
            if meal.row.is_frozen != is_frozen:
                meal.row.is_frozen = is_frozen
                meals.append(meal.row)
        Meal.objects.bulk_update(meals, ["is_frozen"])

        items = _items(batches, frozen)
        rows = {(row.recipe_version_id, row.cook_date): row for row in plan.batches.all()}
        by_pk = {row.pk: row for row in rows.values()}
        existing = {}
        for task in PrepTask.objects.filter(batch__plan=plan):
            task.batch = by_pk[task.batch_id]
            existing[_task_key(task)] = task
        kept, new = [], []
        for item in items:
            task = existing.pop(_item_key(item), None)
            if task is None:
                task = PrepTask(
                    batch=rows[(item.batch.recipe_version.pk, item.batch.cook_day)],
                    kind=item.kind,
                    step=item.step,
                    meal=item.meal.row if item.meal else None,
                )
                new.append(task)
            else:
                kept.append(task)
        if existing:
            PrepTask.objects.filter(pk__in=[task.pk for task in existing.values()]).delete()
        PrepTask.objects.bulk_create(new)

        tasks = kept + new
        _update_states(rows.values(), tasks)
        return _group(_with_tasks(items, tasks))


def _update_states(batches: Iterable[CookingBatch], tasks: Iterable[PrepTask]) -> None:
    checks = defaultdict(list)
    for task in tasks:
        if task.kind == PrepKind.STEP:
            checks[task.batch_id].append(task.checked)
    changed = []
    for batch in batches:
        state = batch_state(checks[batch.pk])
        if batch.state != state:
            batch.state = state
            changed.append(batch)
    CookingBatch.objects.bulk_update(changed, ["state"])


def set_prep_check(task: PrepTask, checked: bool, actor) -> PrepTask:
    """Check or uncheck a prep task and update its batch's state.

    `actor` is the acting user, or anything with a `user` (such as #19's Actor). A task outside
    the user's household, or one a rebuild removed, is a 404.
    """
    user = getattr(actor, "user", actor)
    if user is None or not user.is_authenticated:
        raise Http404
    with transaction.atomic():
        row = (
            PrepTask.objects.select_for_update(of=("self", "batch"))
            .select_related("batch")
            .filter(
                pk=task.pk,
                batch__plan__household_id=acting_household_id(user, Action.CHECK),
            )
            .first()
        )
        if row is None:
            raise Http404
        if row.checked != checked:
            row.checked = checked
            row.save(update_fields=["checked"])
        steps = PrepTask.objects.filter(batch=row.batch, kind=PrepKind.STEP)
        _update_states([row.batch], steps)
        return row
