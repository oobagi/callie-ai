"""Reviewing a run's draft: preview, Save, and Discard (docs/library.md#generate-and-preview).

- `draft_preview(run)` reads a ready draft and returns what the preview shows: meals by day with
  servings, cook days and their batches, shared components, prep, warnings, the ingredients and
  recipes the run made, and the grocery estimate. Saves nothing. Every number comes from
  `planning.services`, the same as for any saved plan.
- `save_draft(run, actor)` clears the draft flag, so the plan joins Saved plans, and moves the run
  to accepted. Saving again returns the same plan (docs/ai.md#jobs).
- `discard_draft(run, actor)` deletes the draft, then the recipes and ingredients the run made
  that nothing else uses, and moves the run to discarded. Discarding again does nothing.

Save and Discard lock the run, recheck that the actor owns the run's household, and lock the
draft through `edits._lock`, so another household's run raises `GenerationRun.DoesNotExist` (a
404 in views) and nothing changes. A run that isn't ready (queued, running, failed, cancelled)
has nothing to save or discard and raises `DraftNotReady`; saved data stays as it was.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import ProtectedError, RestrictedError

from accounts.scoping import acting_household_id
from catalog.models import FavoriteRecipe, Ingredient, Recipe, RecipeKind
from planning.models import MealSlot, PlanTemplate
from planning.services.batches import (
    ComputedBatch,
    PlanError,
    PlanValidationError,
    PlanView,
    ViewMeal,
    compute_batches,
)
from planning.services.edits import Actor, EditError, _lock
from planning.services.prep import PrepDay, compute_prep
from planning.services.shopping import Line, compute_lines
from planning.services.warnings import PlanWarning, plan_warnings

from .models import ACTIVE_STATES, GenerationRun, RunState

__all__ = ["DraftNotReady", "DraftPreview", "discard_draft", "draft_preview", "save_draft"]


class DraftNotReady(EditError):
    """The run has no draft waiting for review."""


@dataclass(frozen=True)
class PreviewMeal:
    """One meal in the draft. `is_new` marks a recipe the run made."""

    meal: ViewMeal
    is_new: bool
    warnings: tuple[PlanWarning, ...] = ()

    @property
    def servings(self) -> Decimal:
        return self.meal.servings


@dataclass(frozen=True)
class PreviewDay:
    """A relative day (0-6) and its meals in slot order."""

    day: int
    meals: tuple[PreviewMeal, ...]
    is_cook_day: bool


@dataclass(frozen=True)
class CookDay:
    """A relative cook day and the batches cooked on it."""

    day: int
    batches: tuple[ComputedBatch, ...]


@dataclass(frozen=True)
class SharedComponent:
    """A component batch that feeds more than one meal or dish. `used_in` names them."""

    batch: ComputedBatch
    used_in: tuple[str, ...]


@dataclass(frozen=True)
class DraftPreview:
    run: GenerationRun
    plan: PlanTemplate
    days: tuple[PreviewDay, ...]
    cook_days: tuple[CookDay, ...]
    shared_components: tuple[SharedComponent, ...]
    prep: dict[int, PrepDay]
    warnings: tuple[PlanWarning, ...]
    new_ingredients: tuple[Ingredient, ...]
    new_recipes: tuple[Recipe, ...]
    groceries: tuple[Line, ...]
    errors: tuple[PlanError, ...]

    @property
    def servings(self) -> Decimal:
        """Every meal's servings, added up."""
        return sum((meal.servings for day in self.days for meal in day.meals), Decimal(0))


# Preview


def draft_preview(run: GenerationRun) -> DraftPreview:
    """What the preview shows for a ready run. Raises `DraftNotReady` for any other run.

    Find the run with `ai.runs.get_run(household, run_id)` first, so it is the viewer's own.
    """
    template = _ready_draft(run)
    view = PlanView.from_template(template)
    batches, errors = compute_batches(view)
    warnings = plan_warnings(view)
    made_recipes = _made(Recipe, run, "recipes")
    new_ids = {recipe.pk for recipe in made_recipes}

    by_meal: dict[ViewMeal, list[PlanWarning]] = {}
    for warning in warnings:
        by_meal.setdefault(warning.meal, []).append(warning)
    meals = sorted(view.meals, key=lambda meal: (meal.day, _slot_rank(meal.slot), meal.slot_index))
    days = tuple(
        PreviewDay(
            day=day,
            meals=tuple(
                PreviewMeal(
                    meal=meal,
                    is_new=meal.recipe_version.recipe_id in new_ids,
                    warnings=tuple(by_meal.get(meal, ())),
                )
                for meal in meals
                if meal.day == day
            ),
            is_cook_day=day in view.cook_days,
        )
        for day in range(template.days)
    )
    cook_days = tuple(
        CookDay(day, tuple(batch for batch in batches if batch.cook_day == day))
        for day in view.cook_days
    )
    return DraftPreview(
        run=run,
        plan=template,
        days=days,
        cook_days=cook_days,
        shared_components=tuple(_shared(batches)),
        prep=compute_prep(view),
        warnings=tuple(warnings),
        new_ingredients=tuple(_made(Ingredient, run, "ingredients")),
        new_recipes=tuple(made_recipes),
        groceries=tuple(compute_lines(view)),
        errors=tuple(errors),
    )


def _ready_draft(run: GenerationRun) -> PlanTemplate:
    if run.state == RunState.ACCEPTED:
        raise DraftNotReady("This plan is already saved.")
    if run.state == RunState.DISCARDED:
        raise DraftNotReady("This draft was discarded.")
    if run.state in ACTIVE_STATES:
        raise DraftNotReady("Callie is still working on this plan.")
    if run.state != RunState.READY:
        raise DraftNotReady("This run has no draft.")
    template = run.draft
    if template is None or not template.is_draft or template.household_id != run.household_id:
        raise DraftNotReady("This draft is gone.")
    return template


def _slot_rank(slot: str) -> int:
    return MealSlot.values.index(slot) if slot in MealSlot.values else len(MealSlot.values)


def _shared(batches: list[ComputedBatch]) -> list[SharedComponent]:
    """Component batches with more than one use: a sauce in two dishes, rice for four lunches."""
    shared = []
    for batch in batches:
        if batch.recipe_version.recipe.kind != RecipeKind.COMPONENT or len(batch.allocations) < 2:
            continue
        used_in = [
            (allocation.consumer or allocation.meal).recipe_version.title
            for allocation in batch.allocations
        ]
        shared.append(SharedComponent(batch, tuple(dict.fromkeys(used_in))))
    return shared


def _made(model, run: GenerationRun, key: str) -> list:
    """The household-only rows the run made that still exist, in the order it made them."""
    ids = [pk for pk in (run.draft_meta or {}).get(key, ()) if isinstance(pk, int)]
    rows = model.objects.filter(pk__in=ids, owner_id=run.household_id).in_bulk()
    return [rows[pk] for pk in ids if pk in rows]


# Save and Discard


def _locked_run(run: GenerationRun, actor: Actor) -> GenerationRun:
    """The run row, locked, if the actor owns its household. Else `DoesNotExist`."""
    user = actor.user
    if user is None or not getattr(user, "is_authenticated", False):
        raise GenerationRun.DoesNotExist("Run not found.")
    row = (
        GenerationRun.objects.select_for_update()
        .filter(pk=run.pk, household_id=acting_household_id(user))
        .first()
    )
    if row is None:
        raise GenerationRun.DoesNotExist("Run not found.")
    return row


def save_draft(run: GenerationRun, actor: Actor) -> PlanTemplate:
    """Save a ready draft to the library and return the saved plan.

    A run already accepted returns the plan it saved. Raises `DraftNotReady` for any other run,
    and `PlanValidationError` if the draft (as edited since) has plan errors; neither saves
    anything.
    """
    with transaction.atomic():
        locked = _locked_run(run, actor)
        if locked.state == RunState.ACCEPTED and locked.draft_id:
            template = _lock(locked.draft, actor.user).plan
        else:
            template = _lock(_ready_draft(locked), actor.user).plan
            _batches, errors = compute_batches(PlanView.from_template(template))
            if errors:
                raise PlanValidationError(errors)
            template.is_draft = False
            template.save(update_fields=["is_draft", "updated_at"])
            locked.state = RunState.ACCEPTED
            locked.save(update_fields=["state"])
    _refresh(run, locked)
    return template


def discard_draft(run: GenerationRun, actor: Actor) -> GenerationRun:
    """Delete a ready draft, and the recipes and ingredients the run made that nothing else uses.

    A run already discarded is left alone. Raises `DraftNotReady` for a saved run or one with no
    draft; nothing is deleted.
    """
    with transaction.atomic():
        locked = _locked_run(run, actor)
        if locked.state != RunState.DISCARDED:
            template = _lock(_ready_draft(locked), actor.user).plan
            template.delete()
            _delete_unused(Recipe, locked, "recipes")
            _delete_unused(Ingredient, locked, "ingredients")
            locked.draft = None
            locked.state = RunState.DISCARDED
            locked.save(update_fields=["draft", "state"])
    _refresh(run, locked)
    return run


def _delete_unused(model, run: GenerationRun, key: str) -> None:
    """Delete the rows the run made, newest first, unless something else uses them: a saved or
    dated plan, another recipe, a shopping line, or a favorite."""
    for row in reversed(_made(model, run, key)):
        if model is Recipe and FavoriteRecipe.objects.filter(recipe=row).exists():
            continue
        try:
            with transaction.atomic():
                row.delete()
        except ProtectedError, RestrictedError:
            continue


def _refresh(run: GenerationRun, locked: GenerationRun) -> None:
    """Copy the committed state onto the caller's instance."""
    run.state = locked.state
    run.draft_id = locked.draft_id
    if locked.draft_id is None:
        run.draft = None
