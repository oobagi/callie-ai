"""Plan draft generation (docs/ai.md#generation-pipeline, steps 3-6).

The runner for new-plan and rotation runs:

1. Freeze the snapshot and shortlist (#28). Reads only.
2. Ask the plan model for a `PlanManifest`: meals pointing at shortlisted recipe IDs or at
   requested new recipes, plus cook days.
3. Check the manifest in Python. A recipe ID that wasn't shortlisted is never accepted. At most
   MAX_RECIPES distinct recipes and MAX_NEW_RECIPES new ones per run.
4. Write the requested recipes in chunks of FILL_CHUNK, one model call each, all at once. Extra
   and repeated recipes are dropped; a chunk missing some gets one more call for just those.
5. Check those recipes in Python.
6. Validate the full draft (`validation.validate_draft`) on a trial write that is always rolled
   back. If it has errors, make one repair call with them, check the repaired plan the same way,
   and fail the run if it still has errors or the model says the request can't be met. Then
   return an `Outcome` whose `save` writes everything.

Every model call happens here, outside any transaction, and goes through `RunWork.run_agent`, so
the repair call counts toward the run's request limit and its recorded usage. `save` runs inside
`execute_run`'s final transaction (after the cancel and owner checks) and writes the
household-only ingredients, the new private recipes, and the draft PlanTemplate, then validates
it again. Any problem raises `RunFailed`, which rolls the whole write back. So a failed or
cancelled run writes nothing.

Quantities never come from the model: meals carry eaters, not servings, and batches, shopping,
and prep are calculated from them by `planning.services`. The model writes only per-batch
ingredient amounts for the recipes it creates, which Python converts to stored units.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal

from asgiref.sync import sync_to_async
from django.db import transaction
from django.db.models import F, Q
from django.db.models.expressions import RawSQL
from django.utils.text import slugify

from accounts.models import Household, HouseholdMember
from catalog.models import (
    UNIT_FOR_DIMENSION,
    Dimension,
    Ingredient,
    PrepStep,
    ProvenanceSource,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeKind,
    RecipeVersion,
    StorageRule,
    hash_content,
)
from planning.models import MealSlot, PlanTemplate, TemplateMeal
from planning.services.graph import CycleError, topological_order
from planning.services.quantities import QuantityError, parse_quantity

from . import scripted, validation
from .agents import make_agent
from .manifest import DraftRepair, NewRecipe, PlanManifest, RecipeBatch
from .models import GenerationRun, RunKind
from .shortlist import RecipeSummary, shortlist
from .snapshot import RequestSnapshot, SnapshotError, build_snapshot
from .work import Outcome, RunFailed, RunWork, register_runner

MAX_RECIPES = validation.MAX_RECIPES
MAX_NEW_RECIPES = 12
FILL_CHUNK = 6
MAX_CATALOG = 300
MAX_STORAGE_RULES = 40
MAX_ERROR = 255

logger = logging.getLogger(__name__)
# A log record's `repair_run` is the run that needed a repair call, and `repair_codes` the error
# codes that called for it (the provider eval reads both).
REPAIR_EVENT = "repair_run"
REPAIR_CODES = "repair_codes"
# How a run fails when the model says the request can't be met.
IMPOSSIBLE = "Callie can't make this plan:"

# Marks a household-only ingredient Callie made up, so the preview lists it under things to
# check (docs/recipes.md#records).
NEW_INGREDIENT_NOTE = "new: check allergens"

UNIT_DIMENSIONS = {
    "g": Dimension.MASS,
    "kg": Dimension.MASS,
    "oz": Dimension.MASS,
    "lb": Dimension.MASS,
    "mL": Dimension.VOLUME,
    "L": Dimension.VOLUME,
    "tsp": Dimension.VOLUME,
    "tbsp": Dimension.VOLUME,
    "cup": Dimension.VOLUME,
    "fl oz": Dimension.VOLUME,
    "qt": Dimension.VOLUME,
    "count": Dimension.COUNT,
}
UNIT_NAMES = {Dimension.MASS: "grams", Dimension.VOLUME: "millilitres", Dimension.COUNT: "a count"}

MANIFEST_INSTRUCTIONS = """\
You plan a household's meal prep. Return a plan manifest.

- Every meal needs a recipe: {"recipe_id": N} for a shortlist recipe, or {"new_recipe": key}
  for one you add to new_recipes. Use only shortlist recipe_ids. When a meal needs something
  the shortlist doesn't have, add it to new_recipes with a short key and point the meal at it.
- New recipes may be dishes, snacks, or components (parts other recipes use, like a sauce).
  At most 12 new recipes, and at most 24 different recipes in the whole plan.
- Fill every requested day (0 is the first day) and meal; snack slots get the requested number
  of snacks per day.
- cook_days are relative days. Every meal draws from the latest cook day on or before it, so
  include day 0. Prefer the requested cook days; respect fridge days and freezing.
- eaters are member IDs; leave empty for everyone in the request.
- Respect every firm exclusion. Soft preferences may bend to the prompt.
- Don't write amounts or servings: Python works those out from the eaters.
"""

FILL_INSTRUCTIONS = """\
Write the requested recipes for a household's meal prep, one batch each.

- Keep each request's key. Dishes and snacks yield servings (yield_unit "count") and have no
  serving_amount. A component yields g, mL, or count and needs serving_amount, one serving.
- Ingredient amounts are for one batch. Measure catalog ingredients in their listed unit (g, mL,
  or count). For anything else, use g for solids, mL for liquids, count for whole items. Guess
  category and exclusion_tags (allergens included) for every ingredient.
- components may use the listed components, by recipe_id, or requested new components, by key.
  Write their amounts in the component's yield unit.
- storage is one of the listed storage rule slugs. equipment lists owned equipment IDs only.
- Never use an ingredient a firm exclusion rules out.
"""

REPAIR_INSTRUCTIONS = """\
Your meal-prep plan failed checks. Fix every listed error and return the whole corrected manifest.

- Each error has a code, a target, and a message. Meal targets are meal:day:slot:index (days
  start at 0); slot targets name a day, slot, and the member who needs a meal there.
- Keep everything that already works. Follow the same rules as before: every meal has a recipe
  ({"recipe_id": N} from the shortlist or {"new_recipe": key} from new_recipes), and every
  requested day, slot, and eater is covered.
- recipes: write out only the new recipes you add or change, in full. New recipes you keep
  unchanged are reused as they are.
- If the request can't be met (for example, every option breaks a firm exclusion), say which
  requirement is impossible, in one short sentence, instead of guessing.
"""


def _failed(message: str) -> RunFailed:
    if len(message) > MAX_ERROR:
        message = message[: MAX_ERROR - 1].rstrip() + "…"
    return RunFailed(message)


@dataclass(frozen=True)
class Context:
    """What the run knows before any model call: the snapshot, shortlist, and storage rules."""

    snapshot: RequestSnapshot
    shortlist: tuple[RecipeSummary, ...]
    storage_rules: tuple[dict, ...]
    catalog: tuple[dict, ...] = ()

    @property
    def by_recipe(self) -> dict[int, RecipeSummary]:
        return {summary.recipe_id: summary for summary in self.shortlist}

    @property
    def components(self) -> tuple[RecipeSummary, ...]:
        return tuple(s for s in self.shortlist if s.kind == RecipeKind.COMPONENT)


def prepare(run: GenerationRun) -> Context:
    try:
        snapshot = build_snapshot(run.household, run.request)
    except SnapshotError as error:
        raise _failed(f"{error} Nothing was saved.") from error
    rules = StorageRule.objects.order_by("slug").values(
        "slug", "food_type", "fridge_days", "freezer_days"
    )[:MAX_STORAGE_RULES]
    # Ingredient names with their stored unit, so new recipes measure them the same way.
    catalog = [
        {"name": name, "unit": UNIT_FOR_DIMENSION[dimension]}
        for name, dimension in Ingredient.objects.visible_to(run.household)
        .order_by("name", "pk")
        .values_list("name", "unit_dimension")[:MAX_CATALOG]
    ]
    return Context(snapshot, tuple(shortlist(snapshot)), tuple(rules), tuple(catalog))


# Step 3: the manifest


@dataclass(frozen=True)
class PlannedMeal:
    day: int
    slot: str
    slot_index: int
    recipe_id: int | None
    new_recipe: str | None
    eaters: tuple[int, ...]


@dataclass
class Plan:
    """A checked manifest, then (after step 4) the new recipes it uses, children first."""

    name: str
    days: int
    cook_days: tuple[int, ...]
    meals: list[PlannedMeal]
    requests: dict[str, RecipeKind]
    recipes: list[NewRecipe] = field(default_factory=list)


def check_manifest(manifest: PlanManifest, context: Context) -> Plan:
    """The manifest's meals, checked against the request and shortlist. Raises `RunFailed`."""
    snapshot = context.snapshot
    days = snapshot.coverage.days
    requests: dict[str, RecipeKind] = {}
    for request in manifest.new_recipes:
        if request.key in requests:
            raise _failed(f"Callie asked for two new recipes named {request.key}.")
        requests[request.key] = RecipeKind(request.kind)
    if len(requests) > MAX_NEW_RECIPES:
        raise _failed(
            f"Callie asked for {len(requests)} new recipes; the limit is {MAX_NEW_RECIPES}."
        )

    cook_days = tuple(sorted(set(manifest.cook_days)))
    if any(day >= days for day in cook_days):
        raise _failed("Callie picked a cook day outside the plan.")

    shortlisted = context.by_recipe
    members = [member.id for member in snapshot.members]
    slots = set(snapshot.coverage.meals)
    taken: dict[tuple[int, str], int] = defaultdict(int)
    meals = []
    for pick in manifest.meals:
        where = f"Day {pick.day + 1} {pick.slot}"
        if pick.day >= days:
            raise _failed(f"Callie planned {where}, which is outside the plan.")
        if pick.slot not in slots:
            raise _failed(f"Callie planned {where}, but {pick.slot} wasn't requested.")
        if pick.recipe_id is not None and pick.recipe_id not in shortlisted:
            raise _failed(f"Callie picked a recipe that wasn't on its list for {where}.")
        if pick.new_recipe is not None and pick.new_recipe not in requests:
            raise _failed(f"Callie used a new recipe it never asked for on {where}.")
        if any(eater not in members for eater in pick.eaters):
            raise _failed(f"Callie added someone outside the request to {where}.")
        index = taken[(pick.day, pick.slot)]
        taken[(pick.day, pick.slot)] += 1
        meals.append(
            PlannedMeal(
                day=pick.day,
                slot=MealSlot(pick.slot),
                slot_index=index,
                recipe_id=pick.recipe_id,
                new_recipe=pick.new_recipe,
                eaters=tuple(dict.fromkeys(pick.eaters)) or tuple(members),
            )
        )

    plan = Plan(manifest.name, days, cook_days, meals, requests)
    _check_recipe_count(plan)
    return plan


def _check_recipe_count(plan: Plan) -> None:
    used = {("id", m.recipe_id) for m in plan.meals if m.recipe_id is not None}
    used |= {("new", key) for key in plan.requests}
    if len(used) > MAX_RECIPES:
        raise _failed(f"Callie's plan uses {len(used)} recipes; the limit is {MAX_RECIPES}.")


# Step 4: fill the gaps


def check_recipes(plan: Plan, written: list[NewRecipe], context: Context) -> Plan:
    """Check the written recipes and keep the ones the plan uses, children first."""
    by_key: dict[str, NewRecipe] = {}
    for recipe in written:
        if recipe.key not in plan.requests or recipe.key in by_key:
            raise _failed(f"Callie wrote a recipe it didn't ask for ({recipe.key}).")
        by_key[recipe.key] = recipe
    missing = [key for key in plan.requests if key not in by_key]
    if missing:
        raise _failed(f"Callie didn't write {missing[0]}.")

    rules = {rule["slug"] for rule in context.storage_rules}
    owned = context.snapshot.equipment_ids
    components = {s.recipe_id: s for s in context.components}
    needs: dict[str, set[str]] = {}
    for key, recipe in by_key.items():
        kind = plan.requests[key]
        title = recipe.title
        if kind == RecipeKind.COMPONENT:
            if recipe.serving_amount is None:
                raise _failed(f"{title} is a component but has no serving size.")
        elif recipe.yield_unit != "count":
            raise _failed(f"{title} should yield servings, not {recipe.yield_unit}.")
        if recipe.storage not in rules:
            raise _failed(f"{title} uses a storage rule Callie doesn't know.")
        if any(item not in owned for item in recipe.equipment):
            raise _failed(f"{title} needs equipment the household doesn't have.")
        needs[key] = set()
        for part in recipe.components:
            if part.recipe_id is not None and part.recipe_id not in components:
                raise _failed(f"{title} uses a component that wasn't on Callie's list.")
            if part.new_recipe is not None:
                if plan.requests.get(part.new_recipe) != RecipeKind.COMPONENT:
                    raise _failed(f"{title} uses {part.new_recipe}, which isn't a new component.")
                if part.new_recipe == key:
                    raise _failed(f"{title} uses itself.")
                needs[key].add(part.new_recipe)

    try:
        order = topological_order(needs)
    except CycleError:
        raise _failed("Callie's new recipes use each other in a loop.") from None

    # Keep only the new recipes a meal reaches, directly or as a component.
    reached = {m.new_recipe for m in plan.meals if m.new_recipe}
    for key in reversed(order):
        if key in reached:
            reached |= needs[key]
    plan.requests = {key: kind for key, kind in plan.requests.items() if key in reached}
    plan.recipes = [by_key[key] for key in order if key in reached]
    _check_recipe_count(plan)
    return plan


async def _ask_manifest(work: RunWork, context: Context) -> PlanManifest:
    agent = make_agent(
        "plan-manifest",
        plan=True,
        test_model=scripted.manifest_model(context),
        output_type=PlanManifest,
        instructions=MANIFEST_INSTRUCTIONS,
    )
    prompt = _json(
        {
            "request": context.snapshot.model_dump(mode="json"),
            "shortlist": [summary.model_dump(mode="json") for summary in context.shortlist],
        }
    )
    result = await work.run_agent(agent, prompt)
    return result.output


async def _write_recipes(
    work: RunWork, context: Context, manifest: PlanManifest
) -> list[NewRecipe]:
    """Ask for the requested recipes, FILL_CHUNK per model call, all chunks at once so a run
    stays inside its timeout. Recipes nobody asked for and repeated keys are dropped. If a chunk
    comes back short, one more call asks for just the missing recipes; still missing fails the
    run. Each chunk's ingredient amounts are checked as soon as it's whole; a problem fails the
    run and cancels the other chunks."""
    requests = list(manifest.new_recipes)
    new_components = _new_components(manifest)
    shared = _fill_context(context, manifest)

    async def ask(chunk, found: dict[str, NewRecipe]) -> None:
        agent = make_agent(
            "plan-recipes",
            plan=True,
            test_model=scripted.recipes_model(context, chunk, new_components),
            output_type=RecipeBatch,
            instructions=FILL_INSTRUCTIONS,
        )
        prompt = _json({**shared, "write": [r.model_dump(mode="json") for r in chunk]})
        result = await work.run_agent(agent, prompt)
        asked = {r.key for r in chunk}
        for recipe in result.output.recipes:
            if recipe.key in asked:
                found.setdefault(recipe.key, recipe)

    async def write(chunk) -> list[NewRecipe]:
        found: dict[str, NewRecipe] = {}
        await ask(chunk, found)
        missing = [r for r in chunk if r.key not in found]
        if missing:
            await ask(missing, found)
            if any(r.key not in found for r in chunk):
                raise _failed("Callie wrote different recipes than it asked for.")
        recipes = [found[r.key] for r in chunk]
        await sync_to_async(check_amounts)(work.run.household, recipes)
        return recipes

    chunks = [requests[i : i + FILL_CHUNK] for i in range(0, len(requests), FILL_CHUNK)]
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(write(chunk)) for chunk in chunks]
    except ExceptionGroup as errors:
        raise _first(errors) from None
    return [recipe for task in tasks for recipe in task.result()]


def _new_components(manifest: PlanManifest) -> list[dict]:
    return [
        {"key": r.key, "title": r.title}
        for r in manifest.new_recipes
        if r.kind == RecipeKind.COMPONENT
    ]


def _fill_context(context: Context, manifest: PlanManifest) -> dict:
    """What a model writing new recipes needs to know, for fill and repair calls."""
    snapshot = context.snapshot
    return {
        "firm_exclusions": [entry.name for entry in snapshot.firm_exclusions],
        "preferences": snapshot.preferences.model_dump(mode="json"),
        "effort": snapshot.effort,
        "equipment": [item.model_dump(mode="json") for item in snapshot.equipment],
        "storage_rules": list(context.storage_rules),
        "catalog": list(context.catalog),
        "components": [
            {"recipe_id": s.recipe_id, "title": s.title, "yield_unit": s.yield_unit}
            for s in context.components
        ],
        "new_components": _new_components(manifest),
    }


def _first(errors: BaseExceptionGroup) -> BaseException:
    """The first real error in a (possibly nested) group, so `execute_run` sees its type."""
    first = errors.exceptions[0]
    return _first(first) if isinstance(first, BaseExceptionGroup) else first


def check_amounts(household: Household, recipes: list[NewRecipe]) -> None:
    """Fail early, before more model calls, if a line's amount can't be stored for its
    ingredient. Reads only."""
    found = match_ingredients(household, [line.name for r in recipes for line in r.ingredients])
    new_dimensions: dict[str, str] = {}
    for recipe in recipes:
        for line in recipe.ingredients:
            key = _key(line.name)
            if key in found:
                ingredient_amount(line.amount, line.unit, found[key], line.name)
            elif (
                new_dimensions.setdefault(key, UNIT_DIMENSIONS[line.unit])
                != UNIT_DIMENSIONS[line.unit]
            ):
                raise _failed(f"Callie measured {line.name} two different ways. Nothing was saved.")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


@register_runner(RunKind.NEW_PLAN, RunKind.ROTATION)
async def generate(work: RunWork) -> Outcome:
    context = await sync_to_async(prepare)(work.run)
    manifest = await _ask_manifest(work, context)
    plan = check_manifest(manifest, context)
    written = await _write_recipes(work, context, manifest) if plan.requests else []
    plan = check_recipes(plan, written, context)
    errors = await sync_to_async(trial_draft)(work.run, plan, context)
    if errors:
        logger.info(
            "Run %s needs a repair: %s",
            work.run.pk,
            errors[0].code,
            extra={REPAIR_EVENT: work.run.pk, REPAIR_CODES: [error.code for error in errors]},
        )
        plan = await _repair(work, context, manifest, written, errors)
        errors = await sync_to_async(trial_draft)(work.run, plan, context)
        if errors:
            raise _failed(f"Callie couldn't fix its plan: {errors[0].message} Nothing was saved.")
    return Outcome(save=lambda run: write_draft(run, plan, context))


# Step 6: validate, with at most one repair call


class _Rollback(Exception):
    def __init__(self, errors: list[validation.DraftError]):
        self.errors = errors


def trial_draft(run: GenerationRun, plan: Plan, context: Context) -> list[validation.DraftError]:
    """The draft's validation errors, from a write that is always rolled back. Targets that name
    a recipe version are rewritten to the recipe ID or new recipe key the model knows."""
    try:
        with transaction.atomic():
            written = _write_draft(run, plan, context)
            errors = validation.validate_draft(written.draft, context.snapshot)
            raise _Rollback([_relabel(error, written.labels) for error in errors])
    except _Rollback as rollback:
        return rollback.errors


def _relabel(error: validation.DraftError, labels: dict[str, str]) -> validation.DraftError:
    return replace(error, target=labels.get(error.target, error.target))


async def _repair(
    work: RunWork,
    context: Context,
    manifest: PlanManifest,
    written: list[NewRecipe],
    errors: list[validation.DraftError],
) -> Plan:
    """One repair call: send the errors with the plan that caused them, then check the repaired
    plan as the first one was. Raises `RunFailed` if the model says the request can't be met."""
    agent = make_agent(
        "plan-repair",
        plan=True,
        test_model=scripted.repair_model(context),
        output_type=DraftRepair,
        instructions=REPAIR_INSTRUCTIONS,
    )
    prompt = _json(
        {
            **_fill_context(context, manifest),
            "request": context.snapshot.model_dump(mode="json"),
            "shortlist": [summary.model_dump(mode="json") for summary in context.shortlist],
            "manifest": manifest.model_dump(mode="json"),
            "new_recipes": [recipe.model_dump(mode="json") for recipe in written],
            "errors": [asdict(error) for error in errors],
        }
    )
    result = await work.run_agent(agent, prompt)
    repair = result.output
    if repair.impossible:
        raise _failed(f"{IMPOSSIBLE} {repair.impossible} Nothing was saved.")

    plan = check_manifest(repair.manifest, context)
    await sync_to_async(check_amounts)(work.run.household, repair.recipes)
    by_key = {recipe.key: recipe for recipe in written}
    by_key.update({recipe.key: recipe for recipe in repair.recipes})
    return check_recipes(plan, [by_key[key] for key in plan.requests if key in by_key], context)


# Writing the draft: new ingredients, new recipes, and the plan


def write_draft(run: GenerationRun, plan: Plan, context: Context) -> None:
    """Write the draft, its new recipes, and new ingredients, then calculate and validate it.

    Runs inside `execute_run`'s final transaction. Raises `RunFailed` on any problem, which
    rolls every write back.
    """
    written = _write_draft(run, plan, context)
    problems = validation.validate_draft(written.draft, context.snapshot)
    if problems:
        raise _failed(f"Callie's plan didn't pass checks: {problems[0].message} Nothing was saved.")
    run.draft = written.draft
    # Keep what the run started with (a free retry's `free_retry_of`).
    run.draft_meta = {
        **run.draft_meta,
        "recipes": written.recipes,
        "ingredients": written.ingredients,
    }


@dataclass(frozen=True)
class Written:
    """A written draft. `recipes` and `ingredients` are the IDs made for it; `labels` maps each
    version's error target to the name the model knows it by ("version:12" -> "recipe:5" or
    "new_recipe:callie-bowl")."""

    draft: PlanTemplate
    recipes: list[int]
    ingredients: list[int]
    labels: dict[str, str]


def _write_draft(run: GenerationRun, plan: Plan, context: Context) -> Written:
    """Write the draft, its new recipes, and new ingredients. Call inside a transaction."""
    household = run.household
    ingredients, made_ingredients = _ingredients(household, plan.recipes, run)
    versions = _shortlisted_versions(household, plan, context)
    made_recipes = []
    new_versions: dict[str, RecipeVersion] = {}
    for recipe in plan.recipes:
        version = _write_recipe(
            household, recipe, plan.requests[recipe.key], ingredients, versions, new_versions
        )
        new_versions[recipe.key] = version
        made_recipes.append(version.recipe_id)

    draft = PlanTemplate(
        household=household,
        name=plan.name or "Plan from Callie",
        days=plan.days,
        cook_days=list(plan.cook_days),
        is_draft=True,
    )
    draft.full_clean()
    draft.save()
    members = HouseholdMember.objects.in_bulk(
        [eater for meal in plan.meals for eater in meal.eaters]
    )
    for meal in plan.meals:
        if any(
            members.get(eater) is None or members[eater].household_id != household.pk
            for eater in meal.eaters
        ):
            raise _failed("Someone in the plan is no longer in the household. Nothing was saved.")
        version = (
            versions[meal.recipe_id]
            if meal.recipe_id is not None
            else new_versions[meal.new_recipe]
        )
        row = TemplateMeal.objects.create(
            template=draft,
            recipe_version=version,
            day=meal.day,
            slot=meal.slot,
            slot_index=meal.slot_index,
        )
        row.eaters.set([members[eater] for eater in meal.eaters])

    labels = {f"version:{v.pk}": f"recipe:{v.recipe_id}" for v in versions.values()}
    labels |= {f"version:{v.pk}": f"new_recipe:{key}" for key, v in new_versions.items()}
    return Written(draft, made_recipes, made_ingredients, labels)


def _shortlisted_versions(
    household: Household, plan: Plan, context: Context
) -> dict[int, RecipeVersion]:
    """The shortlisted version of each existing recipe the plan uses, keyed by recipe ID."""
    wanted = {m.recipe_id for m in plan.meals if m.recipe_id is not None}
    wanted |= {
        part.recipe_id
        for recipe in plan.recipes
        for part in recipe.components
        if part.recipe_id is not None
    }
    by_recipe = context.by_recipe
    version_ids = [by_recipe[recipe_id].version_id for recipe_id in wanted]
    rows = (
        RecipeVersion.objects.visible_to(household)
        .filter(pk__in=version_ids, sealed=True)
        .select_related("recipe")
    )
    found = {version.recipe_id: version for version in rows}
    if set(found) != wanted:
        raise _failed("A recipe Callie picked is no longer available. Nothing was saved.")
    return found


def _key(name: str) -> str:
    return " ".join(name.casefold().split())


def _normal_sql(column: str) -> str:
    """SQL for the same normalizing as `_key`: lower case, trimmed, single spaces."""
    return f"regexp_replace(lower(btrim({column})), '\\s+', ' ', 'g')"


def match_ingredients(household: Household, names) -> dict[str, Ingredient]:
    """Ingredients the household can see, keyed by `_key(name)` for each name that matches one
    by name, slug, or alias, ignoring case and spacing. The household's own come first (it may
    have fixed their tags), then the oldest. One query."""
    keys = sorted({_key(name) for name in names})
    if not keys:
        return {}
    table = Ingredient._meta.db_table
    by_text = RawSQL(
        f"SELECT id FROM {table} WHERE {_normal_sql('name')} = ANY(%s) OR EXISTS "
        f"(SELECT 1 FROM unnest(aliases) AS alias WHERE {_normal_sql('alias')} = ANY(%s))",
        (keys, keys),
    )
    rows = (
        Ingredient.objects.visible_to(household)
        .filter(Q(pk__in=by_text) | Q(slug__in=[_slug_base(key) for key in keys]))
        .order_by(F("owner_id").asc(nulls_last=True), "pk")
    )
    found: dict[str, Ingredient] = {}
    for row in rows:
        for label in (row.name, row.slug.replace("-", " "), *row.aliases):
            found.setdefault(_key(label), row)
    return {key: found[key] for key in keys if key in found}


def _ingredients(
    household: Household, recipes: list[NewRecipe], run: GenerationRun
) -> tuple[dict[str, Ingredient], list[int]]:
    """Each ingredient name the recipes use, matched to one the household can see, or created as
    a household-only ingredient marked "new: check allergens"."""
    uses: dict[str, list] = defaultdict(list)
    for recipe in recipes:
        for line in recipe.ingredients:
            uses[_key(line.name)].append(line)
    if not uses:
        return {}, []

    found = match_ingredients(household, uses)
    made = []
    taken = set(Ingredient.objects.filter(owner=household).values_list("slug", flat=True))
    for key, lines in uses.items():
        if key in found:
            continue
        dimensions = {UNIT_DIMENSIONS[line.unit] for line in lines}
        first = lines[0]
        if len(dimensions) > 1:
            raise _failed(f"Callie measured {first.name} two different ways. Nothing was saved.")
        ingredient = Ingredient(
            owner=household,
            slug=_free_slug(first.name, taken),
            name=first.name,
            category=first.category,
            unit_dimension=dimensions.pop(),
            exclusion_tags=list(dict.fromkeys(str(tag) for tag in first.exclusion_tags)),
            provenance={"source": "ai", "run": run.pk, "note": NEW_INGREDIENT_NOTE},
            reviewed=False,
        )
        ingredient.full_clean()
        ingredient.save()
        found[key] = ingredient
        made.append(ingredient.pk)
    return {key: found[key] for key in uses}, made


def _slug_base(text: str, limit: int = 70) -> str:
    """A slug that fits SLUG_PATTERN: slugify keeps underscores, so they become hyphens."""
    return slugify(text.replace("_", "-"))[:limit].strip("-") or "item"


def _free_slug(name: str, taken: set[str]) -> str:
    base = _slug_base(name)
    slug, n = base, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    taken.add(slug)
    return slug


def _stored_amount(amount: Decimal, unit: str, dimension: str, what: str) -> Decimal:
    """`amount` `unit` in the stored unit of `dimension` (g, mL, or count)."""
    if UNIT_DIMENSIONS[unit] != dimension:
        raise _failed(
            f"Callie measured {what} in {unit}, but it's measured in {UNIT_NAMES[dimension]}."
        )
    return _base(amount, unit, what)


def _base(amount: Decimal, unit: str, what: str) -> Decimal:
    """`amount` `unit` in its own dimension's base unit (g, mL, or count), unrounded."""
    word = "" if unit == "count" else unit
    try:
        return parse_quantity(f"{amount} {word}", UNIT_DIMENSIONS[unit]).amount
    except QuantityError:
        raise _failed(f"Callie wrote an amount for {what} that doesn't work.") from None


def _grams_per_unit(ingredient: Ingredient) -> Decimal | None:
    """Grams in one stored unit of the ingredient (1 g, 1 mL, or 1 count), from its reviewed
    FDC portion, or None when it has none."""
    grams, ml = ingredient.portion_grams, ingredient.portion_ml
    if ingredient.unit_dimension == Dimension.MASS:
        return Decimal(1)
    if ingredient.unit_dimension == Dimension.COUNT:
        return grams or None
    return grams / ml if grams and ml else None


def ingredient_amount(amount: Decimal, unit: str, ingredient: Ingredient, what: str) -> Decimal:
    """A line's amount in the ingredient's stored unit. A line in another dimension ("garlic
    10 g" for garlic counted in cloves) is converted through the ingredient's portion weight
    when it has one; otherwise the run fails."""
    dimension = ingredient.unit_dimension
    line_dimension = UNIT_DIMENSIONS[unit]
    stored = Decimal("0.001")
    if line_dimension == dimension:
        return max(_base(amount, unit, what).quantize(stored), stored)
    per_unit = _grams_per_unit(ingredient)
    grams = None
    if line_dimension == Dimension.MASS:
        grams = _base(amount, unit, what)
    elif line_dimension == Dimension.VOLUME and ingredient.portion_grams and ingredient.portion_ml:
        grams = _base(amount, unit, what) * ingredient.portion_grams / ingredient.portion_ml
    if grams is None or per_unit is None:
        raise _failed(
            f"Callie measured {what} in {unit}, but it's measured in "
            f"{UNIT_NAMES[dimension]} and can't be converted. Nothing was saved."
        )
    return max((grams / per_unit).quantize(stored), stored)


def _write_recipe(
    household: Household,
    recipe: NewRecipe,
    kind: RecipeKind,
    ingredients: dict[str, Ingredient],
    existing: dict[int, RecipeVersion],
    made: dict[str, RecipeVersion],
) -> RecipeVersion:
    """One new private recipe with its first sealed version."""
    taken = set(
        Recipe.objects.filter(
            owner=household, slug__startswith=_slug_base(recipe.title)
        ).values_list("slug", flat=True)
    )
    row = Recipe.objects.create(
        owner=household,
        slug=_free_slug(recipe.title, taken),
        kind=kind,
        provenance_source=ProvenanceSource.AI,
    )
    rule = StorageRule.objects.get(slug=recipe.storage)
    serving = recipe.serving_amount if kind == RecipeKind.COMPONENT else None
    version = RecipeVersion(
        recipe=row,
        household=household,
        number=1,
        title=recipe.title,
        summary=recipe.summary,
        yield_amount=recipe.yield_amount,
        yield_unit=recipe.yield_unit,
        serving_amount=serving,
        storage_rule=rule,
        cuisine_tags=list(dict.fromkeys(recipe.cuisine_tags)),
        category_tags=list(dict.fromkeys(recipe.category_tags)),
        content_hash=hash_content({"new": row.pk, **recipe.model_dump(mode="json")}),
    )
    version.full_clean()
    version.save()
    version.equipment.set(sorted(set(recipe.equipment)))

    for position, line in enumerate(recipe.ingredients):
        ingredient = ingredients[_key(line.name)]
        RecipeIngredient.objects.create(
            version=version,
            ingredient=ingredient,
            position=position,
            amount=ingredient_amount(line.amount, line.unit, ingredient, line.name),
            unit=UNIT_FOR_DIMENSION[ingredient.unit_dimension],
        )
    for position, part in enumerate(recipe.components):
        child = existing[part.recipe_id] if part.recipe_id is not None else made[part.new_recipe]
        dimension = {v: k for k, v in UNIT_FOR_DIMENSION.items()}[child.yield_unit]
        RecipeComponent.objects.create(
            parent=version,
            child=child,
            position=position,
            amount=_stored_amount(part.amount, part.unit, dimension, child.title),
            unit=child.yield_unit,
        )
    for position, step in enumerate(recipe.steps):
        PrepStep.objects.create(
            version=version,
            key=f"step-{position + 1}",
            position=position,
            text=step.text,
            active_minutes=step.active_minutes,
            hands_off_minutes=step.hands_off_minutes,
        )
    version.seal()
    return version
