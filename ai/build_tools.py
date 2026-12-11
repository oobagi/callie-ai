"""Building plans with Callie (#31b, docs/ai.md#tools).

- `build_plan` takes a typed draft (request, manifest, new recipes) and runs it through the
  generation pipeline's checks, math, and validation with no model call. It returns a draft to
  review; nothing saved changes. A connected agent builds plans this way.
- `generate_plan` (heavy work, asks first) queues a generation run on the stronger model. It
  uses one of the week's plans and runs after the turn ends.
- `rework_plan` (heavy work) has the stronger model redo a whole plan inside the turn, so its
  tokens count toward the turn and the weekly Callie budget, not the plan cap. It returns a
  draft to review.

Build and rework drafts hang off a run like a generation's, so Save and Discard work the same.
`draft_meta["source"]` marks them, and they never count as one of the week's plans.
"""

from __future__ import annotations

import dataclasses
from typing import Annotated

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from pydantic import Field
from pydantic_ai import RunContext

from planning.models import MealPlan, MealSlot

from .generation import (
    check_amounts,
    check_manifest,
    check_recipes,
    generate,
    prepare,
    trial_draft,
    write_draft,
)
from .limits import LimitReached, plans_used_this_week, trial_left, week_start
from .manifest import NewRecipe, PlanManifest
from .models import GenerationRun, RunKind, RunState
from .plan_tools import _plan
from .requests import PlanRequest
from .runs import start_run
from .shortlist import _minutes, _summary, current_versions
from .tools import (
    ASKS_FIRST,
    HEAVY_WORK,
    PLAN_ERROR,
    CallieDeps,
    Refusal,
    Step,
    ask,
    callie_tools,
    service,
)
from .usage import record_usage
from .work import RunFailed, RunWork

SOURCE = "source"
BUILT = "build"
REWORK = "rework"
LIBRARY = ["library"]


def _with_recipes(context, household, recipe_ids: set[int]):
    """The generation context with every recipe the caller named added to the shortlist. The
    draft is still validated in full (exclusions, equipment), so the shortlist is only a menu."""
    have = set(context.by_recipe)
    versions = [
        version for version in current_versions(household) if version.recipe_id in recipe_ids - have
    ]
    if not versions:
        return context
    minutes = _minutes([version.pk for version in versions])
    extra = tuple(_summary(v, minutes.get(v.pk, (0, 0)), False) for v in versions)
    return dataclasses.replace(context, shortlist=context.shortlist + extra)


def _used_recipes(manifest: PlanManifest, recipes: list[NewRecipe]) -> set[int]:
    ids = {meal.recipe_id for meal in manifest.meals if meal.recipe_id is not None}
    ids |= {
        part.recipe_id
        for recipe in recipes
        for part in recipe.components
        if part.recipe_id is not None
    }
    return ids


def _draft_step(run: GenerationRun, words: str) -> Step:
    draft = run.draft
    return Step(
        summary=f"{words} {draft.name}",
        changed=LIBRARY,
        data={
            "draft_plan_id": draft.pk,
            "name": draft.name,
            "days": draft.days,
            "meals": draft.meals.count(),
            "next": "Show it to the user; save_draft saves it to the library.",
        },
    )


def _build(deps: CallieDeps, request: PlanRequest, manifest: PlanManifest, recipes):
    household = deps.household
    with transaction.atomic():
        run = GenerationRun.objects.create(
            household=household,
            actor=deps.actor,
            kind=RunKind.NEW_PLAN,
            request=request.model_dump(mode="json"),
            state=RunState.READY,
            week_start=week_start(household),
            draft_meta={SOURCE: BUILT},
            finished_at=timezone.now(),
        )
        try:
            context = _with_recipes(prepare(run), household, _used_recipes(manifest, recipes))
            plan = check_manifest(manifest, context)
            check_amounts(household, recipes)
            plan = check_recipes(plan, recipes, context)
            errors = trial_draft(run, plan, context)
            if errors:
                raise Refusal(
                    PLAN_ERROR,
                    "The draft didn't pass checks. Fix these and call again.",
                    problems=[f"{e.target}: {e.message}" for e in errors],
                )
            write_draft(run, plan, context)
        except RunFailed as error:
            raise Refusal("invalid", str(error).replace("Callie", "The draft")) from None
        run.draft_meta = {**run.draft_meta, SOURCE: BUILT}
        run.save(update_fields=["draft", "draft_meta"])
    return run


@callie_tools.tool
async def build_plan(
    ctx: RunContext[CallieDeps],
    request: PlanRequest,
    manifest: Annotated[
        PlanManifest,
        Field(description="Meals by relative day (0 is the first day), with recipe IDs."),
    ],
    new_recipes: Annotated[
        list[NewRecipe], Field(max_length=12, description="Recipes the manifest asks for.")
    ] = [],  # noqa: B006
) -> Step:
    """Submit a whole plan you designed: Python checks it against the household's exclusions and
    equipment, does the math (servings, batches, prep, shopping), and saves it as a draft to
    review. Saved plans and the calendar don't change."""
    run = await service(_build, ctx.deps, request, manifest, new_recipes)
    return await sync_to_async(_draft_step)(run, "Built a draft:")


@callie_tools.tool(metadata={**ASKS_FIRST, **HEAVY_WORK}, sequential=True)
async def generate_plan(ctx: RunContext[CallieDeps], request: PlanRequest) -> Step:
    """Have Callie's planner write a new plan from scratch. It uses one of this week's plans and
    shows up as a draft to review when it's done, so the user confirms first."""

    def check():
        household = ctx.deps.household
        trial = trial_left(household)
        if trial is not None and trial.plans_left <= 0:
            raise Refusal("limit", "The free plan is used. They can still plan by hand.")
        left = settings.AI_PLANS_PER_WEEK - plans_used_this_week(household)
        if left <= 0:
            raise Refusal("limit", "No plans left this week.")
        if trial is not None:
            return "It uses your free plan."
        return f"It uses 1 of the {left} plans left this week."

    uses = await service(check)
    days = f"{request.days}-day" if request.days > 1 else "1-day"
    ask(ctx, f"Make a new {days} plan? {uses}")
    try:
        run = await service(
            start_run,
            ctx.deps.household,
            RunKind.NEW_PLAN,
            request,
            actor=ctx.deps.actor,
            wait=True,
        )
    except LimitReached as limit:  # Another request took the last plan since the check.
        raise Refusal("limit", limit.message) from None
    return Step(
        summary=f"Started a new {days} plan",
        changed=LIBRARY,
        data={"run_id": run.pk, "next": "It shows up for review when it's done."},
    )


def _rework_request(plan, instructions: str) -> PlanRequest:
    meals = plan.meals.select_related("recipe_version").prefetch_related("eaters")
    rows = list(meals)
    dated = isinstance(plan, MealPlan)
    start = plan.start_date if dated else None
    slots = [slot for slot in MealSlot.values if any(meal.slot == slot for meal in rows)]
    eaters = sorted({eater.pk for meal in rows for eater in meal.eaters.all()})
    cook_days = [
        (day - start).days if dated else day
        for day in (plan.cook_dates if dated else plan.cook_days)
    ]
    lines = [
        f"day {(meal.date - start).days if dated else meal.day} {meal.slot}: "
        f"{meal.recipe_version.title}"
        for meal in rows
    ]
    prompt = f"Rework this plan. {instructions} Now: " + "; ".join(lines)
    return PlanRequest(
        days=plan.days,
        meals=slots or [MealSlot.DINNER],
        eaters=eaters,
        cook_days=sorted(set(cook_days)),
        prompt=prompt[:500],
    )


@callie_tools.tool(metadata=HEAVY_WORK)
async def rework_plan(
    ctx: RunContext[CallieDeps],
    plan_id: int,
    instructions: Annotated[str, Field(max_length=300, description="What to change overall.")],
    saved: bool = False,
) -> Step:
    """Redo a whole plan at once with the planner model, like "make the whole week vegetarian".
    Returns a new draft to review; the plan itself doesn't change. For one meal, edit it
    instead."""
    work = ctx.deps.work
    if work is None:
        raise Refusal("invalid", "Rework runs only in the Callie chat.")

    def start():
        plan = _plan(ctx.deps.household, plan_id, saved)
        request = _rework_request(plan, instructions)
        return GenerationRun.objects.create(
            household=ctx.deps.household,
            actor=ctx.deps.actor,
            kind=RunKind.NEW_PLAN,
            request=request.model_dump(mode="json"),
            state=RunState.RUNNING,
            waits_for_slot=True,  # Not a job: it runs inside this turn.
            week_start=week_start(ctx.deps.household),
            started_at=timezone.now(),
            draft_meta={SOURCE: REWORK},
        )

    run = await service(start)
    sub = RunWork(run)
    try:
        try:
            outcome = await generate(sub)
        finally:
            # The rework's tokens land on the turn, so they spend the Callie budget, not a plan.
            await sync_to_async(record_usage)(work.run, sub.usage, model_names=sub.model_names)

        def finish():
            with transaction.atomic():
                outcome.save(run)
                run.draft_meta = {**run.draft_meta, SOURCE: REWORK}
                run.state = RunState.READY
                run.finished_at = timezone.now()
                run.save(update_fields=["draft", "draft_meta", "state", "finished_at"])
            return run

        run = await service(finish)
    except RunFailed as error:
        await sync_to_async(GenerationRun.objects.filter(pk=run.pk).delete)()
        raise Refusal("invalid", str(error)) from None
    except BaseException:
        await sync_to_async(GenerationRun.objects.filter(pk=run.pk).delete)()
        raise
    return await sync_to_async(_draft_step)(run, "Reworked into a draft:")
