"""Callie's library, calendar, shopping, and prep tools (#31b, docs/ai.md#tools).

- Library: save a draft, save a dated plan to the library, rename, duplicate, favorite, and
  archive saved plans. Names and flags keep the plan's revision.
- Calendar: place a saved plan, or one recipe in one slot, from a date. A clash with meals
  already there needs a choice (keep existing, replace, or keep both); without one the call is
  refused with the clashes listed, so the model can ask. A Replace is undoable in the old plan.
- Shopping: read the household list, add an item, change an amount, check or uncheck. Lines are
  per cook date (docs/shopping.md).
- Prep: read a plan's prep days.
"""

from __future__ import annotations

import datetime
from typing import Annotated, Literal

from pydantic import Field
from pydantic_ai import RunContext

from ai.drafts import save_draft as save_run_draft
from ai.models import GenerationRun
from catalog.models import Recipe
from planning.models import PlanTemplate
from planning.services.batches import PlanView, _day_label
from planning.services.edits import EditError
from planning.services.library import (
    InRotation,
    archive_template,
    duplicate_template,
    rename_template,
    save_to_library,
    set_template_favorite,
)
from planning.services.placement import CHOICES, apply_placement, preview_placement
from planning.services.prep import compute_prep
from planning.services.quantities import format_quantity
from planning.services.shopping import (
    ShoppingError,
    add_custom_item,
    household_shopping,
    set_item_checked,
    set_user_amount,
)

from .plan_tools import MAX_RESULTS, Saved, Slot, _day_json, _plan, _today
from .tools import CallieDeps, Refusal, Step, callie_tools, reads, service

MAX_LINES = 80
MAX_TASKS = 60
LIBRARY = ["library"]

Choice = Literal["keep_existing", "replace", "keep_both"]


def _saved_plan(deps: CallieDeps, plan_id: int) -> PlanTemplate:
    return _plan(deps.household, plan_id, True)


async def _library_step(ctx, action, plan_id: int, summary, **kwargs) -> Step:
    def run():
        plan = action(_saved_plan(ctx.deps, plan_id), actor=ctx.deps.edit_actor(), **kwargs)
        return plan.pk, plan.name

    pk, name = await service(run)
    return Step(summary=summary(name), changed=LIBRARY, data={"plan_id": pk, "name": name})


# Library


@callie_tools.tool
async def save_draft(ctx: RunContext[CallieDeps], plan_id: int) -> Step:
    """Save a draft plan (from build_plan, a rework, or a generation) to the library."""

    def run():
        draft = _saved_plan(ctx.deps, plan_id)
        source = GenerationRun.objects.filter(household=ctx.deps.household, draft=draft).first()
        if source is None:
            raise EditError("That plan isn't a draft waiting for review.")
        plan = save_run_draft(source, ctx.deps.edit_actor())
        return plan.pk, plan.name

    pk, name = await service(run)
    return Step(summary=f"Saved {name} to the library", changed=LIBRARY, data={"plan_id": pk})


@callie_tools.tool
async def save_plan_to_library(
    ctx: RunContext[CallieDeps],
    plan_id: Annotated[int, Field(description="A dated plan's ID.")],
    name: str,
) -> Step:
    """Copy a dated plan's meals into a new saved plan. Later edits on either side stay apart."""

    def run():
        plan = save_to_library(
            _plan(ctx.deps.household, plan_id, False), name, ctx.deps.edit_actor()
        )
        return plan.pk, plan.name

    pk, saved = await service(run)
    return Step(summary=f"Saved {saved} to the library", changed=LIBRARY, data={"plan_id": pk})


@callie_tools.tool
async def rename_saved_plan(ctx: RunContext[CallieDeps], plan_id: int, name: str) -> Step:
    """Rename a saved plan or draft."""
    return await _library_step(
        ctx, lambda plan, actor: rename_template(plan, name, actor), plan_id, "Renamed to {}".format
    )


@callie_tools.tool
async def duplicate_saved_plan(ctx: RunContext[CallieDeps], plan_id: int) -> Step:
    """Copy a saved plan into a new one named "<name> copy"."""
    return await _library_step(ctx, duplicate_template, plan_id, "Made {}".format)


@callie_tools.tool
async def favorite_saved_plan(
    ctx: RunContext[CallieDeps], plan_id: int, favorite: bool = True
) -> Step:
    """Favorite or unfavorite a saved plan."""
    word = "Favorited" if favorite else "Unfavorited"
    return await _library_step(
        ctx,
        lambda plan, actor: set_template_favorite(plan, favorite, actor),
        plan_id,
        lambda name: f"{word} {name}",
    )


@callie_tools.tool
async def archive_saved_plan(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    remove_from_rotation: Annotated[
        bool, Field(description="True only if the user agreed to take it off the rotation.")
    ] = False,
) -> Step:
    """Archive a saved plan so it leaves the lists. Dated plans already placed stay."""

    def archive(plan, actor):
        try:
            return archive_template(plan, actor, remove_from_rotation=remove_from_rotation)
        except InRotation:
            raise Refusal(
                "in_rotation",
                "This plan is in the rotation. Ask the user, then call again with "
                "remove_from_rotation true.",
            ) from None

    return await _library_step(ctx, archive, plan_id, "Archived {}".format)


# Calendar


def _clash_data(clash) -> dict:
    return {
        "date": clash.date.isoformat(),
        "slot": clash.slot,
        "new": [meal.recipe_version.title for meal in clash.new],
        "already_there": [meal.recipe_version.title for meal in clash.existing],
    }


@callie_tools.tool
async def place_on_calendar(
    ctx: RunContext[CallieDeps],
    start_date: Annotated[str, Field(description="The first date, like 2026-12-14.")],
    saved_plan_id: int | None = None,
    recipe_id: int | None = None,
    slot: Annotated[Slot | None, Field(description="Needed when placing one recipe.")] = None,
    clash_choice: Annotated[
        Choice | None,
        Field(description="What to do where meals are already planned. Ask the user first."),
    ] = None,
) -> Step:
    """Put a saved plan on the calendar from a date, or one recipe on a date in a slot. Makes a
    dated plan with its own shopping and prep."""

    def run():
        household = ctx.deps.household
        if (saved_plan_id is None) == (recipe_id is None):
            raise EditError("Give saved_plan_id or recipe_id, not both.")
        try:
            start = datetime.date.fromisoformat(start_date.strip())
        except ValueError:
            raise EditError("Give the start as a date, like 2026-12-14.") from None
        if saved_plan_id is not None:
            source = _saved_plan(ctx.deps, saved_plan_id)
        else:
            source = Recipe.objects.visible_to(household).get(pk=recipe_id)
        preview = preview_placement(household, source, start, slot)
        if preview.clashes and clash_choice is None:
            return None, [_clash_data(clash) for clash in preview.clashes]
        choices = {clash.key: clash_choice for clash in preview.clashes}
        plan = apply_placement(preview, choices, ctx.deps.edit_actor())
        return plan, len(preview.clashes)

    plan, clashes = await service(run)
    if plan is None:
        raise Refusal(
            "clash",
            f"Meals are already planned there. Ask the user, then call again with clash_choice "
            f"({', '.join(CHOICES)}).",
            clashes=clashes[:MAX_RESULTS],
        )
    words = f"{_day_label(plan.start_date)} to {_day_label(plan.end_date)}"
    if plan.days == 1:
        words = _day_label(plan.start_date)
    return Step(
        summary=f"Put {plan.name or 'the plan'} on the calendar for {words}",
        changed=["plan", "shopping", "calendar"],
        data={"plan_id": plan.pk, "revision": plan.revision, "clashes": clashes},
    )


# Shopping


@reads(callie_tools)
async def read_shopping_list(
    ctx: RunContext[CallieDeps],
    start: Annotated[str | None, Field(description="First cook date; default today.")] = None,
    end: Annotated[str | None, Field(description="Last cook date; default two weeks on.")] = None,
) -> Step:
    """The household shopping list for batches cooked between two dates, plus its own items.
    Each line has the item IDs to pass to the shopping tools."""

    def read():
        household = ctx.deps.household
        try:
            first = datetime.date.fromisoformat(start) if start else _today(household)
            last = datetime.date.fromisoformat(end) if end else first + datetime.timedelta(14)
        except ValueError:
            raise EditError("Give dates like 2026-12-14.") from None
        found = household_shopping(household, first, last)
        units = household.units
        lines = [
            {
                "item_ids": line.item_ids,
                "name": line.ingredient.name,
                "cook_date": line.items[0].cook_date.isoformat(),
                "amount": line.format(units),
                "edited": line.user_amount is not None,
                "checked": line.checked,
            }
            for line in found.lines
        ]
        lines += [
            {
                "item_ids": [item.pk],
                "name": item.name,
                "cook_date": None,
                "amount": None
                if item.user_amount is None
                else format_quantity(item.user_amount, item.unit_dimension, units),
                "edited": item.user_amount is not None,
                "checked": item.checked,
            }
            for item in found.custom
        ]
        return {
            "start": first.isoformat(),
            "end": last.isoformat(),
            "lines": lines[:MAX_LINES],
            "more": len(lines) > MAX_LINES,
        }

    return Step(summary="Read the shopping list", data=await service(read))


def _shopping(function, *args):
    try:
        return function(*args)
    except ShoppingError as error:
        raise EditError(str(error)) from None


@callie_tools.tool
async def add_shopping_item(
    ctx: RunContext[CallieDeps],
    name: str,
    amount: Annotated[float | None, Field(description="Optional, like 2.")] = None,
) -> Step:
    """Add the household's own item to the shopping list, like paper towels."""
    item = await service(_shopping, add_custom_item, ctx.deps.household, name, amount)
    return Step(
        summary=f"Added {item.name} to the shopping list",
        changed=["shopping"],
        data={"item_ids": [item.pk]},
    )


@callie_tools.tool
async def set_shopping_amount(
    ctx: RunContext[CallieDeps],
    item_ids: Annotated[list[int], Field(min_length=1, max_length=20)],
    amount: Annotated[
        float | None, Field(description="The new total in the line's unit, or null to reset.")
    ],
) -> Step:
    """Change how much of a shopping line to buy, or put back the computed amount."""

    def change():
        rows = _shopping(set_user_amount, ctx.deps.household, item_ids, amount)
        return rows[0].ingredient.name if rows[0].ingredient_id else rows[0].name

    name = await service(change)
    words = "Reset" if amount is None else "Changed"
    return Step(summary=f"{words} the amount of {name}", changed=["shopping"], data={})


@callie_tools.tool
async def check_shopping_items(
    ctx: RunContext[CallieDeps],
    item_ids: Annotated[list[int], Field(min_length=1, max_length=60)],
    checked: bool = True,
) -> Step:
    """Check off (bought) or uncheck shopping lines. Pass a line's item IDs together."""
    count = await service(_shopping, set_item_checked, ctx.deps.household, item_ids, checked)
    word = "Checked" if checked else "Unchecked"
    return Step(
        summary=f"{word} {count} shopping item{'s' if count != 1 else ''}",
        changed=["shopping"],
        data={"count": count},
    )


# Prep


@reads(callie_tools)
async def read_prep(ctx: RunContext[CallieDeps], plan_id: int, saved: Saved = False) -> Step:
    """A plan's prep days: each cook day's tasks in order, with minutes and checks."""

    def read():
        plan = _plan(ctx.deps.household, plan_id, saved)
        days = compute_prep(PlanView.of(plan))
        out, count = [], 0
        for day, prep in sorted(days.items()):
            tasks = []
            for item in prep.tasks:
                if count >= MAX_TASKS:
                    break
                count += 1
                text = (
                    item.step.text[:200]
                    if item.step
                    else (f"Thaw {item.meal.recipe_version.title}" if item.meal else item.kind)
                )
                tasks.append(
                    {
                        "recipe": item.batch.recipe_version.title,
                        "task": text,
                        "active_minutes": item.active_min,
                        "hands_off_minutes": item.hands_off_min,
                        "checked": item.checked,
                    }
                )
            out.append(
                {
                    "day": _day_json(day),
                    "active_minutes": prep.active_min,
                    "hands_off_minutes": prep.hands_off_min,
                    "tasks": tasks,
                }
            )
        return {"plan_id": plan.pk, "name": plan.name, "days": out}

    data = await service(read)
    return Step(summary=f"Read prep for {data['name'] or 'the plan'}", data=data)
