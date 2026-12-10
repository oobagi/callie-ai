"""Save to library: copy a dated plan's meals into a new saved plan (docs/library.md#editing).

The copy uses relative days counted from the dated plan's start. Later edits on either side don't
affect the other (docs/data.md#saved-patterns-vs-dated-instances).
"""

from __future__ import annotations

from django.db import transaction

from planning.models import MealPlan, PlanTemplate, TemplateMeal
from planning.services.batches import PlanValidationError, PlanView, compute_batches
from planning.services.edits import Actor, EditError, _lock

_NAME = PlanTemplate._meta.get_field("name").max_length


def save_to_library(plan: MealPlan, name: str, actor: Actor) -> PlanTemplate:
    """Copy a dated plan's meals and cook days into a new saved plan named `name`.

    Raises `MealPlan.DoesNotExist` for a plan outside the actor's household, `EditError` for a
    blank or long name or a removed plan, and `PlanValidationError` if the copy would have errors.
    Any of these saves nothing. The dated plan is unchanged.
    """
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        raise EditError("Name the plan.")
    if len(name) > _NAME:
        raise EditError(f"Use a name of {_NAME} characters or fewer.")
    if not isinstance(plan, MealPlan):
        raise TypeError("Save to library copies a dated plan.")

    with transaction.atomic():
        dated = _lock(plan, actor.user).plan
        start = dated.start_date
        template = PlanTemplate.objects.create(
            household_id=dated.household_id,
            name=name,
            days=dated.days,
            cook_days=sorted((day - start).days for day in dated.cook_dates),
        )
        for meal in dated.meals.prefetch_related("eaters"):
            row = TemplateMeal.objects.create(
                template=template,
                recipe_version_id=meal.recipe_version_id,
                day=(meal.date - start).days,
                slot=meal.slot,
                slot_index=meal.slot_index,
                servings_override=meal.servings_override,
            )
            row.eaters.set(meal.eaters.all())
        _batches, errors = compute_batches(PlanView.from_template(template))
        if errors:
            raise PlanValidationError(errors)
        return template
