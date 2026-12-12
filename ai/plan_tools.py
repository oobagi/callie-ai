"""Callie's read and plan-edit tools (#31a, docs/ai.md#tools).

The chat and MCP (#65b) share them. Each tool takes the household from `ctx.deps`, looks every ID
up inside it, and calls the service the screens use:

- Reads are bounded and change nothing.
- A plan is a dated plan (`plan_id`) or, with `saved=true`, a saved plan or draft. A dated plan's
  days are dates ("2026-12-14"); a saved plan's are day numbers from 0.
- A plan edit carries the revision it read and calls `apply_edit` once, so it stores one
  PlanChange, recorded as Callie with its run or as the connected agent. A stale revision, an
  unknown ID, or an edit the plan can't take is a refusal the model can fix and retry.
- An edit that would break a firm exclusion (an allergy or firm diet) of a meal's eaters or the
  household is refused and rolled back. The user can still make it by hand.
- Removing a dated plan asks first. `undo_plan_change` is the plan page's Undo; `undo_turn`
  (chat only) reverts a whole reply.
"""

from __future__ import annotations

import datetime
import zoneinfo
from decimal import Decimal, InvalidOperation
from typing import Annotated

from django.db import transaction
from django.db.models import Q
from pydantic import BaseModel, Field
from pydantic_ai import RunContext

from accounts.models import Household
from accounts.profiles import profile_id
from catalog.models import Ingredient, OwnedEquipment, RecipeVersion, StorageRule
from catalog.services.recipes import (
    IngredientLine,
    RecipeChanges,
    RecipeFilters,
    Show,
    StepLine,
    create_household_recipe,
    create_private_version,
    get_recipe,
    recipe_list,
    version_lines,
)
from planning.models import MealPlan, MealSlot, PlanState, PlanTemplate
from planning.services.batches import _day_label
from planning.services.edits import (
    AddCookDay,
    AddMeal,
    ChangeEaters,
    ChangeRecipe,
    ChangeServings,
    DeleteMeal,
    EditError,
    MoveMeal,
    apply_edit,
    undo,
)
from planning.services.placement import remove_plan as remove_dated_plan
from planning.services.warnings import DIET, plan_warnings

from .tools import (
    BreaksFirmExclusion,
    CallieDeps,
    Step,
    ask,
    asks_first,
    callie_tools,
    chat_tools,
    reads,
    service,
)

MAX_RESULTS = 20
MAX_STEPS = 30
MAX_LINES = 40

Slot = Annotated[str, Field(description="breakfast, lunch, dinner, or snack")]
Day = Annotated[
    str,
    Field(description="A dated plan's day as a date (2026-12-14), or a saved plan's day number."),
]
Revision = Annotated[int, Field(description="The plan revision you read with read_plan.")]
Saved = Annotated[
    bool, Field(description="True for a saved plan or draft, false for a dated plan.")
]


# Helpers. All run on Django's thread through `service`.


def _today(household: Household) -> datetime.date:
    try:
        zone = zoneinfo.ZoneInfo(household.timezone)
    except zoneinfo.ZoneInfoNotFoundError, ValueError:
        zone = datetime.UTC
    return datetime.datetime.now(zone).date()


def _plan(household: Household, plan_id: int, saved: bool) -> MealPlan | PlanTemplate:
    """The household's plan. A removed dated plan is gone as far as tools go."""
    if saved:
        return PlanTemplate.objects.get(pk=plan_id, household=household, is_hidden=False)
    return MealPlan.objects.exclude(state=PlanState.REMOVED).get(pk=plan_id, household=household)


def _day(plan: MealPlan | PlanTemplate, value) -> datetime.date | int:
    if isinstance(plan, MealPlan):
        try:
            return datetime.date.fromisoformat(str(value).strip())
        except ValueError:
            raise EditError("Give the day as a date, like 2026-12-14.") from None
    try:
        return int(str(value).strip())
    except ValueError:
        raise EditError(f"Give the day as a day number from 0 to {plan.days - 1}.") from None


def _day_json(day) -> str | int:
    return day.isoformat() if isinstance(day, datetime.date) else day


def _version(household: Household, recipe_id: int) -> RecipeVersion:
    """The version of a recipe this household uses now. Http404 for anything else."""
    _recipe, version = get_recipe(household, recipe_id)
    return version


def _amount(value) -> Decimal:
    try:
        amount = Decimal(str(value))
    except InvalidOperation, ValueError:
        raise EditError(f"Not an amount: {value!r}") from None
    if not amount.is_finite() or amount <= 0:
        raise EditError("Amounts must be above zero.")
    return amount


def _where(plan, meal) -> str:
    day = meal.date if isinstance(plan, MealPlan) else meal.day
    return f"{_day_label(day)} {MealSlot(meal.slot).label.lower()}"


def _plan_data(plan: MealPlan | PlanTemplate) -> dict:
    dated = isinstance(plan, MealPlan)
    meals = plan.meals.select_related("recipe_version").prefetch_related("eaters")
    meals = meals.order_by("date" if dated else "day", "slot", "slot_index", "id")
    data = {
        "plan_id": plan.pk,
        "saved": not dated,
        "name": plan.name,
        "revision": plan.revision,
        "days": plan.days,
        "cook_days": [_day_json(day) for day in (plan.cook_dates if dated else plan.cook_days)],
        "meals": [
            {
                "meal_id": meal.pk,
                "day": _day_json(meal.date if dated else meal.day),
                "slot": meal.slot,
                "recipe_id": meal.recipe_version.recipe_id,
                "title": meal.recipe_version.title,
                "eater_ids": sorted(eater.pk for eater in meal.eaters.all()),
                "servings": None
                if meal.servings_override is None
                else float(meal.servings_override),
            }
            for meal in meals
        ],
        "warnings": [warning.message for warning in plan_warnings(plan)][:MAX_RESULTS],
    }
    if dated:
        data.update(
            start_date=plan.start_date.isoformat(),
            end_date=plan.end_date.isoformat(),
            state=plan.state,
        )
    else:
        data.update(is_draft=plan.is_draft)
    return data


def _diet_problems(plan) -> dict[tuple, str]:
    """Diet warnings by meal and message, so a new meal with the same problem as an old one in
    the same slot still counts as new."""
    return {
        (warning.target_id, warning.message): warning.message
        for warning in plan_warnings(plan)
        if warning.kind == DIET
    }


def _edit(deps: CallieDeps, plan_id: int, saved: bool, revision, make_op, *, diet=True):
    """Make one edit and return (change, plan). Refused and rolled back if it adds a firm
    exclusion problem. `make_op(plan)` builds the op from the locked-down plan."""
    with transaction.atomic():
        plan = _plan(deps.household, plan_id, saved)
        op = make_op(plan)
        before = _diet_problems(plan) if diet else {}
        change = apply_edit(plan, op, revision, deps.edit_actor())
        if diet:
            after = _diet_problems(plan)
            added = sorted({after[key] for key in after.keys() - before.keys()})
            if added:
                raise BreaksFirmExclusion(added)
    return change, plan


def _edited(change, plan) -> Step:
    changed = ["plan", "shopping"] if isinstance(plan, MealPlan) else ["plan"]
    return Step(
        summary=change.summary,
        changed=changed,
        data={
            "plan_id": plan.pk,
            "saved": not isinstance(plan, MealPlan),
            "revision": plan.revision,
        },
    )


async def _edit_step(ctx: RunContext[CallieDeps], plan_id, saved, revision, make_op, **kw):
    change, plan = await service(_edit, ctx.deps, plan_id, saved, revision, make_op, **kw)
    return _edited(change, plan)


# Reads


@reads(callie_tools)
async def read_household(ctx: RunContext[CallieDeps]) -> Step:
    """The household: members (with their IDs, portion sizes, diets, and allergies; `is_you`
    marks the person you're talking to), shared diets and allergies, dislikes, cook days, meals
    and snacks, and owned equipment."""

    def read():
        household = ctx.deps.household
        members = household.members.order_by("position", "id")
        you = profile_id(ctx.deps.actor)
        equipment = OwnedEquipment.objects.filter(household=household).select_related("equipment")
        return {
            "name": household.name,
            "members": [
                {
                    "member_id": member.pk,
                    "name": member.name,
                    "is_you": member.pk == you,
                    "portion_size": float(member.portion_size),
                    "diet": member.diet or [],
                    "allergens": member.allergens or [],
                    "dislikes": member.dislikes or [],
                }
                for member in members
            ],
            "diet": household.diet or [],
            "allergens": household.allergens or [],
            "dislikes": household.dislikes or [],
            "cook_days": household.cook_days or [],
            "meals": household.meals,
            "snacks": household.snacks,
            "effort": household.effort,
            "equipment": sorted(row.equipment.name for row in equipment)[:MAX_LINES],
            "today": _today(household).isoformat(),
        }

    return Step(summary="Read the household", data=await service(read))


@reads(callie_tools)
async def search_recipes(
    ctx: RunContext[CallieDeps], query: str = "", favorites_only: bool = False
) -> Step:
    """Find recipes by name or ingredient words. Returns at most 20, with each recipe's ID."""

    def search():
        show = Show.FAVORITES if favorites_only else Show.ALL
        cards = recipe_list(ctx.deps.household, RecipeFilters(query=query[:100], show=show))
        return {
            "recipes": [
                {
                    "recipe_id": card.recipe.pk,
                    "title": card.version.title,
                    "kind": card.recipe.kind,
                    "total_minutes": card.total_minutes,
                    "favorite": card.is_favorite,
                    "private": card.is_private,
                    "missing_equipment": bool(card.missing_equipment),
                }
                for card in cards[:MAX_RESULTS]
            ],
            "more": len(cards) > MAX_RESULTS,
        }

    return Step(summary="Searched recipes", data=await service(search))


@reads(callie_tools)
async def read_recipe(ctx: RunContext[CallieDeps], recipe_id: int) -> Step:
    """A recipe as this household uses it: yield, how it keeps, ingredients with their IDs and
    per-batch amounts, components, and steps."""

    def read():
        version = _version(ctx.deps.household, recipe_id)
        ingredients, components, steps = version_lines(version)
        return {
            "recipe_id": version.recipe_id,
            "title": version.title,
            "yield": f"{version.yield_amount.normalize():f} {version.yield_unit}",
            "storage_rule": version.storage_rule.slug if version.storage_rule_id else None,
            "ingredients": [
                {
                    "ingredient_id": row.ingredient_id,
                    "name": row.ingredient.name,
                    "amount": float(row.amount),
                    "unit": row.unit,
                }
                for row in ingredients[:MAX_LINES]
            ],
            "components": [
                {"recipe_id": part.child.recipe_id, "title": part.child.title}
                for part in components[:MAX_LINES]
            ],
            "steps": [step.text[:300] for step in steps[:MAX_STEPS]],
        }

    data = await service(read)
    return Step(summary=f"Read {data['title']}", data=data)


@reads(callie_tools)
async def search_ingredients(ctx: RunContext[CallieDeps], query: str) -> Step:
    """Find ingredients by name. Returns at most 20, with each one's ID, unit (g, ml, or count),
    and exclusion tags (allergens and diets it breaks)."""

    def search():
        words = query.strip()[:100]
        rows = Ingredient.objects.visible_to(ctx.deps.household).filter(
            Q(name__icontains=words) | Q(aliases__contains=[words.lower()])
        )
        rows = list(rows.order_by("name")[: MAX_RESULTS + 1])
        return {
            "ingredients": [
                {
                    "ingredient_id": row.pk,
                    "name": row.name,
                    "unit": {"mass": "g", "volume": "ml"}.get(row.unit_dimension, "count"),
                    "exclusion_tags": row.exclusion_tags,
                }
                for row in rows[:MAX_RESULTS]
            ],
            "more": len(rows) > MAX_RESULTS,
        }

    return Step(summary="Searched ingredients", data=await service(search))


@reads(callie_tools)
async def list_storage_rules(ctx: RunContext[CallieDeps]) -> Step:
    """How food keeps: each rule's slug, food type, and fridge and freezer days. A new recipe
    needs one."""

    def read():
        rows = StorageRule.objects.order_by("food_type")[:60]
        return {
            "storage_rules": [
                {
                    "slug": row.slug,
                    "food_type": row.food_type,
                    "fridge_days": row.fridge_days,
                    "freezer_days": row.freezer_days,
                }
                for row in rows
            ]
        }

    return Step(summary="Read storage rules", data=await service(read))


@reads(callie_tools)
async def list_plans(ctx: RunContext[CallieDeps]) -> Step:
    """The calendar's dated plans from a week ago on, and the saved plans and drafts in the
    library, with their IDs. At most 20 of each."""

    def read():
        household = ctx.deps.household
        since = _today(household) - datetime.timedelta(days=7)
        dated = [
            plan
            for plan in MealPlan.objects.filter(household=household)
            .exclude(state=PlanState.REMOVED)
            .order_by("start_date", "id")
            if plan.end_date >= since
        ][:MAX_RESULTS]
        saved = PlanTemplate.objects.filter(
            household=household, is_hidden=False, is_archived=False
        ).order_by("-updated_at", "-id")[:MAX_RESULTS]
        return {
            "dated_plans": [
                {
                    "plan_id": plan.pk,
                    "name": plan.name,
                    "start_date": plan.start_date.isoformat(),
                    "end_date": plan.end_date.isoformat(),
                    "revision": plan.revision,
                }
                for plan in dated
            ],
            "saved_plans": [
                {
                    "plan_id": plan.pk,
                    "name": plan.name,
                    "days": plan.days,
                    "is_draft": plan.is_draft,
                    "favorite": plan.is_favorite,
                    "revision": plan.revision,
                }
                for plan in saved
            ],
        }

    return Step(summary="Read the calendar and library", data=await service(read))


@reads(callie_tools)
async def read_plan(ctx: RunContext[CallieDeps], plan_id: int, saved: Saved = False) -> Step:
    """A plan's revision, cook days, meals (meal ID, day, slot, recipe, eater IDs, servings),
    and warnings. Read it before editing; edits carry its revision."""
    data = await service(lambda: _plan_data(_plan(ctx.deps.household, plan_id, saved)))
    return Step(summary=f"Read {data['name'] or 'the plan'}", data=data)


# Plan edits. Each makes one PlanChange.


@callie_tools.tool
async def change_meal_recipe(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    meal_id: int,
    recipe_id: int,
    saved: Saved = False,
) -> Step:
    """Swap a meal's recipe for another recipe."""
    return await _edit_step(
        ctx,
        plan_id,
        saved,
        revision,
        lambda plan: ChangeRecipe(meal_id, _version(ctx.deps.household, recipe_id)),
    )


@callie_tools.tool
async def change_meal_servings(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    meal_id: int,
    servings: Annotated[
        float | None, Field(description="Servings, or null to go back to the eaters' portions.")
    ],
    saved: Saved = False,
) -> Step:
    """Set how many servings a meal makes."""
    return await _edit_step(
        ctx, plan_id, saved, revision, lambda plan: ChangeServings(meal_id, servings), diet=False
    )


@callie_tools.tool
async def change_meal_eaters(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    meal_id: int,
    eater_ids: Annotated[list[int], Field(description="Member IDs from read_household.")],
    saved: Saved = False,
) -> Step:
    """Set who eats a meal."""
    return await _edit_step(
        ctx, plan_id, saved, revision, lambda plan: ChangeEaters(meal_id, tuple(eater_ids))
    )


@callie_tools.tool
async def move_meal(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    meal_id: int,
    day: Day,
    slot: Slot,
    saved: Saved = False,
) -> Step:
    """Move a meal to another day or slot."""
    return await _edit_step(
        ctx,
        plan_id,
        saved,
        revision,
        lambda plan: MoveMeal(meal_id, _day(plan, day), slot),
        diet=False,
    )


@callie_tools.tool
async def add_meal(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    recipe_id: int,
    day: Day,
    slot: Slot,
    eater_ids: Annotated[list[int], Field(description="Member IDs from read_household.")],
    servings: float | None = None,
    saved: Saved = False,
) -> Step:
    """Add a meal to a plan. Servings default to the eaters' portion sizes."""
    return await _edit_step(
        ctx,
        plan_id,
        saved,
        revision,
        lambda plan: AddMeal(
            _version(ctx.deps.household, recipe_id),
            _day(plan, day),
            slot,
            tuple(eater_ids),
            servings,
        ),
    )


@callie_tools.tool
async def delete_meal(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    meal_id: int,
    saved: Saved = False,
) -> Step:
    """Delete a meal from a plan."""
    return await _edit_step(
        ctx, plan_id, saved, revision, lambda plan: DeleteMeal(meal_id), diet=False
    )


@callie_tools.tool
async def add_cook_day(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    day: Day,
    saved: Saved = False,
) -> Step:
    """Add a cook day. Meals after it draw from new batches cooked that day, which keeps food
    inside its fridge days."""
    return await _edit_step(
        ctx, plan_id, saved, revision, lambda plan: AddCookDay(_day(plan, day)), diet=False
    )


class IngredientAmount(BaseModel):
    ingredient_id: int
    amount: float = Field(description="Per batch, in the ingredient's unit (g, ml, or count).")


@callie_tools.tool
async def substitute_ingredient(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    revision: Revision,
    meal_id: int,
    replace_ingredient_id: int,
    with_ingredient_id: int,
    amount: Annotated[
        float | None,
        Field(description="Per batch, in the new ingredient's unit. Needed if units differ."),
    ] = None,
    saved: Saved = False,
) -> Step:
    """Use another ingredient in one meal's recipe, like tofu instead of chicken. Saves a
    private version of the recipe for this household and puts it on the meal."""

    def swap():
        household = ctx.deps.household
        names = {}

        def make_op(plan):
            meal = plan.meals.select_related("recipe_version").get(pk=meal_id)
            version = meal.recipe_version
            new = Ingredient.objects.visible_to(household).get(pk=with_ingredient_id)
            rows, _components, steps = version_lines(version)
            lines = []
            for row in rows:
                if row.ingredient_id != replace_ingredient_id:
                    lines.append(IngredientLine(row.ingredient, row.amount))
                    continue
                if amount is not None:
                    quantity = _amount(amount)
                elif new.unit_dimension == row.ingredient.unit_dimension:
                    quantity = row.amount
                else:
                    raise EditError(f"{new.name} is measured differently; give an amount.")
                names.update(old=row.ingredient.name, new=new.name, where=_where(plan, meal))
                lines.append(IngredientLine(new, quantity))
            if not names:
                raise EditError(
                    f"{version.title} has no ingredient with that ID at its top level. "
                    "It may be inside a component recipe."
                )
            changes = RecipeChanges(
                title=version.title,
                ingredients=lines,
                steps=[
                    StepLine(step.text, step.active_minutes, step.hands_off_minutes, step.key)
                    for step in steps
                ],
            )
            return ChangeRecipe(meal, create_private_version(household, version, changes))

        change, plan = _edit(ctx.deps, plan_id, saved, revision, make_op)
        step = _edited(change, plan)
        step.summary = f"Used {names['new']} instead of {names['old']} in {names['where']}"
        step.changed = [*step.changed, "recipes"]
        return step

    return await service(swap)


@callie_tools.tool
async def create_recipe(
    ctx: RunContext[CallieDeps],
    title: str,
    servings: Annotated[float, Field(description="Servings one batch makes.")],
    storage_rule: Annotated[str, Field(description="A slug from list_storage_rules.")],
    ingredients: Annotated[list[IngredientAmount], Field(max_length=MAX_LINES)],
    steps: Annotated[list[str], Field(max_length=MAX_STEPS)],
) -> Step:
    """Write a new recipe for this household from existing ingredients. Returns its recipe ID,
    ready to add to a plan."""

    def create():
        household = ctx.deps.household
        rule = StorageRule.objects.filter(slug=storage_rule).first()
        if rule is None:
            raise EditError("Unknown storage rule. Pick a slug from list_storage_rules.")
        found = Ingredient.objects.visible_to(household).in_bulk(
            [line.ingredient_id for line in ingredients]
        )
        missing = [line.ingredient_id for line in ingredients if line.ingredient_id not in found]
        if missing:
            raise EditError(f"Unknown ingredient IDs: {missing}")
        version = create_household_recipe(
            household,
            RecipeChanges(
                title=title[:120],
                ingredients=[
                    IngredientLine(found[line.ingredient_id], _amount(line.amount))
                    for line in ingredients
                ],
                steps=[StepLine(text[:1000]) for text in steps],
                yield_amount=_amount(servings),
                storage_rule=rule,
            ),
        )
        return Step(
            summary=f"Wrote a new recipe: {version.title}",
            changed=["recipes"],
            data={"recipe_id": version.recipe_id, "title": version.title},
        )

    return await service(create)


@callie_tools.tool
async def undo_plan_change(
    ctx: RunContext[CallieDeps], plan_id: int, revision: Revision, saved: Saved = False
) -> Step:
    """Undo a plan's latest change, like the plan page's Undo. Calling it again steps further
    back."""

    def run():
        plan = _plan(ctx.deps.household, plan_id, saved)
        change = undo(plan, revision, ctx.deps.edit_actor())
        step = _edited(change, plan)
        step.summary = f"Undid: {change.summary}"
        return step

    return await service(run)


@asks_first(callie_tools)
async def remove_plan(ctx: RunContext[CallieDeps], plan_id: int) -> Step:
    """Take a dated plan off the calendar. Its shopping lines and prep progress go with it, and
    Undo can't bring it back, so the user confirms first."""
    plan = await service(_plan, ctx.deps.household, plan_id, False)
    name = plan.name or "this plan"
    dates = f"{_day_label(plan.start_date)} to {_day_label(plan.end_date)}"
    ask(
        ctx,
        f"Remove {name} ({dates}) from the calendar? Its shopping checks and prep progress go "
        "with it.",
    )
    await service(remove_dated_plan, plan, ctx.deps.edit_actor())
    return Step(
        summary=f"Removed {name} from the calendar",
        changed=["plan", "shopping"],
        data={"plan_id": plan.pk},
    )


# Chat only


@chat_tools.tool
async def undo_turn(ctx: RunContext[CallieDeps]) -> Step:
    """Undo the plan changes your last reply made that changed something, all at once. Use it
    when the user says "undo that"."""
    from .turns import undo_last_turn

    work = ctx.deps.work
    summaries = await service(undo_last_turn, work.run if work else None, ctx.deps.actor)
    return Step(
        summary=f"Undid {len(summaries)} change{'s' if len(summaries) != 1 else ''}",
        changed=["plan", "shopping"],
        data={"undone": summaries},
    )
