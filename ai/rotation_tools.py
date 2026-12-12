"""Callie's rotation tools (#71, docs/ai.md#tools, docs/schedules.md).

Each tool calls the service the Rotation page uses (`rotation.services`), so the week rules live
in one place: weeks that landed keep their plans, skipped weeks still count, and row edits move
only later weeks. Tools act now. Skipping a week that already landed asks first, since its dated
plan comes off the planner.

Every call is logged on the run (`StepToolset`). Undo is the opposite tool, as on the page: an
add is undone by `remove_from_rotation` with the `entry_id` it returns, a skip by
`unskip_rotation_week`, turning on by turning off.
"""

from __future__ import annotations

import datetime
from typing import Annotated

from pydantic import Field
from pydantic_ai import RunContext

from accounts.models import Household
from planning.models import MealSlot, PlanState, PlanTemplate
from planning.services.edits import EditError
from rotation.models import Rotation, RotationEntry, RunResult
from rotation.services import edits
from rotation.services.callie import approve_rotation_draft as approve_draft
from rotation.services.callie import sync_callie_weeks
from rotation.services.weeks import household_today, row_weeks, week_end

from .plan_tools import _version
from .tools import INVALID, CallieDeps, Refusal, Step, ask, callie_tools, may_ask, reads, service

CHANGED = ["rotation"]
NO_ROTATION = "This household has no rotation yet. Add a plan to it first."

Week = Annotated[datetime.date, Field(description="The Monday the week starts, like 2026-12-14.")]
EntryId = Annotated[int, Field(description="A row's entry_id from read_rotation.")]


def week_words(start: datetime.date) -> str:
    """ "Nov 23–29", or "Nov 30–Dec 6" across a month."""
    end = week_end(start)
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def _rotation(household: Household) -> Rotation:
    rotation = Rotation.objects.filter(household=household).first()
    if rotation is None:
        raise EditError(NO_ROTATION)
    return rotation


def _entry(household: Household, entry_id: int) -> RotationEntry:
    return RotationEntry.objects.select_related("rotation", "template").get(
        pk=entry_id, rotation__household=household
    )


def _row_name(entry: RotationEntry) -> str:
    return entry.template.name if entry.template_id else "New plan from Callie"


def _row(row) -> dict:
    entry, run = row.entry, row.run
    data = {
        "entry_id": entry.pk,
        "position": entry.position,
        "name": _row_name(entry),
        "week_start": row.week_start.isoformat() if row.week_start else None,
        "result": run.result if run else "",
    }
    if entry.template_id:
        data["plan_id"] = entry.template_id
    else:
        data["callie_request"] = {"prompt": entry.prompt, "days": entry.days, "meals": entry.meals}
    if run is not None and run.reason:
        data["reason"] = run.reason
    return data


def _read(household: Household) -> dict:
    rotation = Rotation.objects.filter(household=household).first()
    today = household_today(household)
    if rotation is None:
        return {"today": today.isoformat(), "is_on": False, "started_on": None, "rows": []}
    sync_callie_weeks(rotation, today)
    return {
        "today": today.isoformat(),
        "is_on": rotation.is_on,
        "started_on": rotation.started_on.isoformat() if rotation.started_on else None,
        "rows": [_row(row) for row in row_weeks(rotation, today)],
        "drafts_waiting": [
            run.week_start.isoformat()
            for run in rotation.runs.filter(result=RunResult.DRAFT_WAITING, week_start__gte=today)
        ],
    }


# Read-only for MCP scopes, though it first brings Callie weeks up to date with their AI runs
# (`sync_callie_weeks`), as the Rotation page does before showing them. That writes only
# derived results, never anything the user chose.
@reads(callie_tools)
async def read_rotation(ctx: RunContext[CallieDeps]) -> Step:
    """The household's rotation: on or off, and each row in order with its `entry_id`, the next
    week it lands (a Monday), and that week's result (placed, skipped, draft_waiting,
    not_approved, failed, or empty if it hasn't come up). Weeks with a Callie draft waiting for
    approval are in `drafts_waiting`."""
    return Step(summary="Read the rotation", data=await service(_read, ctx.deps.household))


@callie_tools.tool
async def add_to_rotation(
    ctx: RunContext[CallieDeps],
    plan_id: Annotated[int | None, Field(description="A saved plan to add.")] = None,
    recipe_id: Annotated[
        int | None, Field(description="A recipe to add as a 1-day plan with one meal.")
    ] = None,
    slot: Annotated[MealSlot, Field(description="The recipe's meal.")] = MealSlot.DINNER,
    callie_prompt: Annotated[
        str | None,
        Field(description="What Callie should plan fresh each time this row comes up."),
    ] = None,
    days: Annotated[int, Field(ge=1, le=7, description="Days in a Callie plan.")] = 7,
    meals: Annotated[list[MealSlot], Field(description="Meals in a Callie plan.")] = [  # noqa: B006
        MealSlot.DINNER
    ],
) -> Step:
    """Add one row at the end of the rotation: a saved plan, a recipe, or a request Callie plans
    fresh each time (that uses one of the week's plans). Give exactly one of plan_id, recipe_id,
    or callie_prompt. Adding doesn't turn the rotation on. Undo with remove_from_rotation."""
    given = [value for value in (plan_id, recipe_id, callie_prompt) if value is not None]
    if len(given) != 1:
        raise Refusal(INVALID, "Give exactly one of plan_id, recipe_id, or callie_prompt.")

    def add():
        household = ctx.deps.household
        if plan_id is not None:
            template = PlanTemplate.objects.get(pk=plan_id, household=household, is_hidden=False)
            return edits.add_to_rotation(household, template=template)
        if recipe_id is not None:
            return edits.add_to_rotation(
                household, recipe=_version(household, recipe_id), slot=slot
            )
        request = {"prompt": callie_prompt, "days": days, "meals": [MealSlot(m) for m in meals]}
        return edits.add_to_rotation(household, callie_request=request)

    row = await service(add)
    name = await service(_row_name, row.entry)
    return Step(
        summary=f"Added {name} to the rotation for {week_words(row.week_start)}",
        changed=CHANGED,
        data={"entry_id": row.entry.pk, "week_start": row.week_start.isoformat()},
    )


@callie_tools.tool
async def remove_from_rotation(ctx: RunContext[CallieDeps], entry_id: EntryId) -> Step:
    """Remove a row. Later weeks move up; weeks already on the planner stay. Removing the last
    row turns the rotation off."""

    def remove():
        entry = _entry(ctx.deps.household, entry_id)
        name = _row_name(entry)
        edits.remove_entry(entry)
        return name

    name = await service(remove)
    return Step(
        summary=f"Removed {name} from the rotation", changed=CHANGED, data={"entry_id": entry_id}
    )


@callie_tools.tool
async def move_rotation_row(
    ctx: RunContext[CallieDeps],
    entry_id: EntryId,
    position: Annotated[int, Field(ge=0, description="The new spot; 0 is first.")],
) -> Step:
    """Move a row to a new spot in the list. Only weeks that haven't landed change."""

    def move():
        entry = _entry(ctx.deps.household, entry_id)
        rows = edits.move_entry(entry, position)
        return _row_name(entry), [row.pk for row in rows]

    name, order = await service(move)
    return Step(
        summary=f"Moved {name} to spot {position + 1} in the rotation",
        changed=CHANGED,
        data={"entry_ids": order},
    )


@callie_tools.tool
async def set_rotation_on(ctx: RunContext[CallieDeps], on: bool) -> Step:
    """Turn the rotation on (Callie puts each week's plan on the planner a week ahead) or off
    (nothing new lands; weeks already on the planner stay)."""

    def switch():
        rotation = _rotation(ctx.deps.household)
        if not on:
            edits.turn_off(rotation)
            return None
        return edits.turn_on(rotation)

    placed = await service(switch)
    if placed is None:
        return Step(summary="Turned the rotation off", changed=CHANGED, data={"is_on": False})
    data = {"is_on": True, "started_on": placed.rotation.started_on.isoformat()}
    if placed.failed:
        data["problem"] = placed.error or next(
            (run.reason for run in placed.runs if run.result == RunResult.FAILED), ""
        )
    changed = [*CHANGED, "plan", "shopping"] if placed.runs else CHANGED
    return Step(summary="Turned the rotation on", changed=changed, data=data)


@may_ask(callie_tools)
async def skip_rotation_week(ctx: RunContext[CallieDeps], week_start: Week) -> Step:
    """Skip a week: nothing lands that week, and it still counts as that row's turn. If the week
    is already on the planner, its dated plan comes off, so the user confirms first. Undo with
    unskip_rotation_week before the week starts."""
    words = week_words(week_start)

    def skip(confirm: bool) -> tuple[str | None, bool]:
        """Skips the week and says whether a plan came off, or returns the landed plan's name
        when it needs a yes first."""
        rotation = _rotation(ctx.deps.household)
        on_planner = rotation.runs.filter(week_start=week_start, meal_plan__isnull=False)
        removes = on_planner.exclude(meal_plan__state=PlanState.REMOVED).exists()
        try:
            edits.skip_week(rotation, week_start, confirm=confirm, actor=ctx.deps.edit_actor())
        except edits.OnPlanner as landed:
            return landed.plan.name or "Its plan", False
        return None, removes

    landed, removed = await service(skip, ctx.tool_call_approved)
    if landed is not None:
        ask(ctx, f"Skip {words}? {landed} comes off your planner for that week.")
        _, removed = await service(skip, True)
    return Step(
        summary=f"Skipped {words} in the rotation",
        changed=[*CHANGED, "plan", "shopping"] if removed else CHANGED,
        data={"week_start": week_start.isoformat()},
    )


@callie_tools.tool
async def unskip_rotation_week(ctx: RunContext[CallieDeps], week_start: Week) -> Step:
    """Don't skip a week, so it lands as usual. A week whose skip took its plan off the planner
    gets that plan back, checks and all, until the week ends; any other week only before it
    starts."""

    def unskip():
        return edits.unskip_week(
            _rotation(ctx.deps.household), week_start, actor=ctx.deps.edit_actor()
        )

    placed = await service(unskip)
    changed = [*CHANGED, "plan", "shopping"] if placed else CHANGED
    return Step(
        summary=f"Put {week_words(week_start)} back in the rotation",
        changed=changed,
        data={"week_start": week_start.isoformat()},
    )


@callie_tools.tool
async def approve_rotation_draft(ctx: RunContext[CallieDeps], week_start: Week) -> Step:
    """Approve the Callie draft waiting for a rotation week (`drafts_waiting` in read_rotation):
    it's saved to the library and placed on that week."""

    def approve():
        rotation = _rotation(ctx.deps.household)
        run = rotation.runs.select_related("rotation").get(week_start=week_start)
        return approve_draft(run, ctx.deps.edit_actor())

    plan = await service(approve)
    return Step(
        summary=f"Approved {plan.name} for {week_words(week_start)}",
        changed=[*CHANGED, "plan", "shopping", "library"],
        data={"plan_id": plan.pk, "week_start": week_start.isoformat()},
    )
