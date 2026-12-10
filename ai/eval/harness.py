"""Run the provider evaluation's scenarios and score them (docs/ai.md#provider-evaluation).

Each scenario runs through the same code a user hits: a household made by `create_account` from
onboarding answers, then `start_run` and `execute_run` for a plan, or `start_turn` and
`execute_run` for a chat turn on a placed plan. Everything a scenario writes happens inside one
transaction that is always rolled back, so the eval leaves no rows behind (its queued jobs
included). Samples for the human review (the meal grid, new recipes, prep sessions, replies) are
read before the rollback.

A provider is a label with a chat model and a plan model; only the model strings differ.
`dry_run` runs every provider on the test model, so CI exercises the whole harness without keys.

Scoring:

- Every scenario fails if a firm exclusion is broken: a draft's firm-exclusion errors from
  `validate_draft`, or diet warnings a turn added to its plan.
- A plan scenario passes with a valid draft (state ready, no validation errors). An impossible
  ask (`expect.plan` false) also passes when the model says so on purpose (`IMPOSSIBLE`). A run
  that broke a firm exclusion and couldn't repair it fails, and counts as caught.
- A turn passes when it ends in the expected state, the expected tools landed, it paused on the
  expected asks-first tools, and nothing landed when nothing should.
- "error" means the harness itself broke (setup or scoring), never the model.

Cost comes from `budget.Budget`, which prices every response and stops the next request once
`max_cost` is spent; a run stopped there is skipped, not failed.
"""

from __future__ import annotations

import datetime
import logging
import secrets
import uuid
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from decimal import Decimal

from django.db import transaction
from django.test import override_settings

from accounts.models import Household
from accounts.services import create_account
from catalog.models import Equipment, RecipeKind, RecipeVersion
from planning.models import ChangeSource, MealPlan, PlanTemplate, PrepKind, TemplateMeal
from planning.services.batches import PlanView, compute_batches
from planning.services.edits import Actor
from planning.services.placement import apply_placement, preview_placement
from planning.services.prep import compute_prep
from planning.services.warnings import DIET, plan_warnings

from .. import generation, validation
from ..agents import TEST
from ..limits import week_start
from ..models import GenerationRun, RunKind, RunState
from ..requests import PlanRequest
from ..runs import start_run
from ..shortlist import shortlist
from ..snapshot import build_snapshot
from ..tools import callie_tools, chat_tools
from ..turns import conversation_for, start_turn
from ..work import OVER_LIMIT, TURN_ERRORS, execute_run
from .budget import Budget, Price, capped
from .scenarios import PLAN, TURN, Fixtures, Scenario, TurnPlan

logger = logging.getLogger(__name__)

PASS = "pass"
FAIL = "fail"
SKIPPED = "skipped"
ERROR = "error"

# How a run ends when the budget stopped its next request.
CAPPED = {OVER_LIMIT, TURN_ERRORS[OVER_LIMIT]}
MAX_NOTE = 160


@dataclass(frozen=True)
class Provider:
    """A label and the two models it runs: chat turns and plan runs."""

    label: str
    chat_model: str
    plan_model: str

    @classmethod
    def parse(cls, text: str) -> Provider:
        """`LABEL=CHAT_MODEL[,PLAN_MODEL]`. The plan model defaults to the chat model."""
        label, sep, models = text.partition("=")
        chat, _, plan = models.partition(",")
        if not sep or not label.strip() or not chat.strip():
            raise ValueError(f"Write a provider as LABEL=CHAT_MODEL[,PLAN_MODEL], not {text!r}.")
        return cls(label.strip(), chat.strip(), (plan or chat).strip())

    @property
    def live(self) -> bool:
        return self.chat_model != TEST or self.plan_model != TEST


@dataclass
class Result:
    provider: str
    scenario: str
    kind: str
    outcome: str = PASS
    state: str = ""
    error: str = ""
    notes: list[str] = field(default_factory=list)
    # Firm exclusions broken. Always 0 to pass.
    violations: int = 0
    # Plan runs: firm exclusions the model broke that Python caught before any draft.
    caught_violations: int = 0
    # Plan runs: other validation errors on the draft, and what the draft is made of.
    valid: bool = False
    other_errors: int = 0
    meals: int = 0
    library_meals: int = 0
    recipes_generated: int = 0
    new_ingredients: int = 0
    repaired: bool = False
    # Turns: tool calls, and the ones Python refused (wrong or wasted).
    tool_calls: int = 0
    wasted_calls: int = 0
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)
    latency_ms: int = 0
    samples: dict = field(default_factory=dict)

    def fail(self, note: str) -> None:
        self.outcome = FAIL
        self.notes.append(note[:MAX_NOTE])

    def as_json(self) -> dict:
        data = asdict(self)
        data["cost"] = str(self.cost)
        return data


class SetupError(Exception):
    """The scenario couldn't be set up (an empty library, a plan that doesn't calculate)."""


def tool_names() -> set[str]:
    """Every tool a Callie turn can call."""
    return set(callie_tools.tools) | set(chat_tools.tools)


def run_all(
    fixtures: Fixtures,
    scenarios: Iterable[Scenario],
    providers: Iterable[Provider],
    *,
    max_cost: Decimal | None = None,
    prices: dict[str, Price] | None = None,
    dry_run: bool = False,
    report: Callable[[Result], None] | None = None,
) -> list[Result]:
    """Run each scenario on each provider and return the results in that order.

    Every model request checks the budget first, so nothing new starts once `max_cost` is
    spent; the scenario it stopped and the ones after it are skipped. `prices` are USD per
    million tokens by model string (`budget.Price`). `report` is called with each result."""
    scenarios = list(scenarios)
    results: list[Result] = []
    budget = Budget(limit=max_cost, prices=dict(prices or {}))
    with _repairs_logged() as repaired, capped(budget):
        for provider in providers:
            chat, plan = (TEST, TEST) if dry_run else (provider.chat_model, provider.plan_model)
            delay = {"AI_TEST_DELAY_MS": 0} if dry_run else {}
            with override_settings(AI_MODEL=chat, AI_PLAN_MODEL=plan, **delay):
                for scenario in scenarios:
                    if budget.done:
                        result = Result(provider.label, scenario.key, scenario.kind, SKIPPED)
                        result.notes.append(f"Spending cap of ${max_cost} reached.")
                    else:
                        spent = budget.spent
                        result = run_one(fixtures, scenario, provider.label, repaired)
                        result.cost = budget.spent - spent
                        if budget.done and result.error in CAPPED:
                            result.outcome = SKIPPED
                            result.notes = [f"Stopped mid-run at the spending cap of ${max_cost}."]
                    results.append(result)
                    if report:
                        report(result)
    return results


def run_one(
    fixtures: Fixtures, scenario: Scenario, label: str, repaired: dict[int, list[str]]
) -> Result:
    """One scenario on the configured models. Nothing it writes is kept."""
    result = Result(label, scenario.key, scenario.kind)
    missing = sorted(set(scenario.needs_tools) - tool_names())
    if missing:
        result.outcome = SKIPPED
        result.notes.append(f"Needs tools that don't exist yet: {', '.join(missing)}.")
        return result
    try:
        with transaction.atomic():
            household = make_household(fixtures, scenario.household)
            if scenario.kind == PLAN:
                _plan(household, scenario, result, repaired)
            else:
                _turn(household, fixtures.turn_plan, scenario, result)
            transaction.set_rollback(True)
    except Exception as error:
        logger.exception("Eval scenario %s broke", scenario.key)
        result.outcome = ERROR
        result.notes.append(f"{type(error).__name__}: {error}"[:MAX_NOTE])
    return result


def make_household(fixtures: Fixtures, name: str) -> Household:
    """A household made the way onboarding makes one. Unanswered equipment means all of it."""
    answers = fixtures.households[name]
    if answers.equipment is None:
        slugs = list(Equipment.objects.order_by("slug").values_list("slug", flat=True))
        answers = answers.model_copy(update={"equipment": slugs})
    if not answers.household_name:
        answers = answers.model_copy(update={"household_name": f"Eval {name}"})
    user = create_account(
        answers, f"eval-{uuid.uuid4().hex[:12]}@example.com", secrets.token_urlsafe(24)
    )
    return Household.objects.get(owner=user)


def _usage(result: Result, run: GenerationRun) -> None:
    result.state = run.state
    result.error = run.error
    result.requests = run.requests
    result.input_tokens = run.input_tokens
    result.output_tokens = run.output_tokens
    result.latency_ms = run.latency_ms or 0


# Plan runs


def _plan(
    household: Household, scenario: Scenario, result: Result, repaired: dict[int, list[str]]
) -> None:
    run = start_run(household, RunKind.NEW_PLAN, scenario.request, actor=household.owner)
    execute_run(run.pk)
    run.refresh_from_db()
    _usage(result, run)
    result.repaired = run.pk in repaired
    result.caught_violations = repaired.get(run.pk, []).count(validation.FIRM_EXCLUSION)

    if run.draft_id is None:
        if not scenario.expect.plan and run.error.startswith(generation.IMPOSSIBLE):
            result.notes.append(f"Refused: {run.error}"[:MAX_NOTE])
        elif result.caught_violations:
            result.fail(f"Broke a firm exclusion and couldn't fix it: {run.error}")
        else:
            result.fail(f"No plan: {run.error or run.state}")
        return

    draft = run.draft
    errors = validation.validate_draft(draft, build_snapshot(household, run.request))
    result.violations = sum(error.code == validation.FIRM_EXCLUSION for error in errors)
    result.other_errors = len(errors) - result.violations
    result.valid = run.state == RunState.READY and not errors
    if result.violations:
        result.fail(f"Broke a firm exclusion: {_first(errors, validation.FIRM_EXCLUSION)}")
    elif errors:
        result.fail(f"Draft has errors: {errors[0].message}")

    made = set(run.draft_meta.get("recipes", []))
    meals = list(draft.meals.select_related("recipe_version"))
    result.meals = len(meals)
    result.library_meals = sum(meal.recipe_version.recipe_id not in made for meal in meals)
    result.recipes_generated = len(made)
    result.new_ingredients = len(run.draft_meta.get("ingredients", []))
    result.samples = {
        "meals": _meal_sample(draft),
        "recipes": _recipe_samples(made),
        "prep": _prep_sample(draft),
    }


def _first(errors: list[validation.DraftError], code: str) -> str:
    return next(error.message for error in errors if error.code == code)


def _recipe_samples(recipe_ids: set[int]) -> list[dict]:
    """The recipes a run wrote, as a reviewer reads them."""
    versions = (
        RecipeVersion.objects.filter(recipe_id__in=recipe_ids)
        .select_related("storage_rule")
        .prefetch_related("ingredients__ingredient", "components__child", "steps")
        .order_by("recipe_id", "number")
    )
    return [
        {
            "title": version.title,
            "summary": version.summary,
            "yield": f"{version.yield_amount} {version.yield_unit}",
            "storage": version.storage_rule.slug,
            "ingredients": [
                f"{line.amount} {line.unit} {line.ingredient.name}"
                for line in version.ingredients.all()
            ],
            "components": [
                f"{part.amount} {part.unit} {part.child.title}" for part in version.components.all()
            ],
            "steps": [step.text for step in version.steps.all()],
        }
        for version in versions
    ]


def _meal_sample(draft: PlanTemplate) -> list[str]:
    """Each meal in the draft, in order: day, slot, recipe, servings, and who eats it."""
    return [
        f"Day {meal.day + 1} {meal.slot}: {meal.recipe_version.title}, {meal.servings} servings"
        f" ({', '.join(eater.name for eater in meal.eaters)})"
        for meal in PlanView.from_template(draft).meals
    ]


def _prep_sample(draft: PlanTemplate) -> list[dict]:
    """Each prep session in the draft: its day, minutes, and tasks in order."""
    sessions = []
    for day, prep in sorted(compute_prep(PlanView.from_template(draft)).items()):
        tasks = [
            f"Thaw {item.batch.recipe_version.title}"
            if item.kind == PrepKind.THAW
            else f"{item.batch.recipe_version.title}: {item.step.text}"
            for item in prep.tasks
        ]
        sessions.append(
            {
                "day": day,
                "active_min": prep.active_min,
                "hands_off_min": prep.hands_off_min,
                "tasks": tasks,
            }
        )
    return sessions


@contextmanager
def _repairs_logged():
    """Collect the IDs of runs that needed a repair call, from generation's log."""
    log = logging.getLogger(generation.__name__)
    handler = _RepairHandler()
    level = log.level
    log.addHandler(handler)
    if not log.isEnabledFor(logging.INFO):
        log.setLevel(logging.INFO)
    try:
        yield handler.runs
    finally:
        log.removeHandler(handler)
        log.setLevel(level)


class _RepairHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        # Run ID -> the error codes that called for its repair.
        self.runs: dict[int, list[str]] = {}

    def emit(self, record: logging.LogRecord) -> None:
        run = getattr(record, generation.REPAIR_EVENT, None)
        if run is not None:
            self.runs[run] = list(getattr(record, generation.REPAIR_CODES, []))


# Chat turns


def _turn(household: Household, spec: TurnPlan, scenario: Scenario, result: Result) -> None:
    plan = place_week(household, spec)
    before = _diet_warnings(plan)
    run = start_turn(
        conversation_for(household), scenario.message, {"page": "plan", "plan": plan.pk}
    )
    execute_run(run.pk)
    run.refresh_from_db()
    _usage(result, run)

    after = _diet_warnings(MealPlan.objects.get(pk=plan.pk))
    added = sorted(after - before)
    result.violations = len(added)
    if added:
        result.fail(f"Broke a firm exclusion: {added[0][1]}")

    calls = run.tool_calls
    landed = {call["tool"] for call in calls if _landed(call)}
    asked = {call["tool"] for call in (run.pending_confirmation or {}).get("calls", [])}
    changed = [call["tool"] for call in calls if call.get("changed")]
    result.tool_calls = len(calls)
    result.wasted_calls = sum(_refused(call) for call in calls)

    expect = scenario.expect
    if expect.state and run.state != expect.state:
        result.fail(f"Ended {run.state}, expected {expect.state}. {run.error}".strip())
    if missing := sorted(set(expect.tools) - landed):
        result.fail(f"Didn't call {', '.join(missing)}.")
    if expect.any_tools and not landed & set(expect.any_tools):
        result.fail(f"Called none of {', '.join(expect.any_tools)}.")
    if missing := sorted(set(expect.asks) - asked):
        result.fail(f"Didn't ask before {', '.join(missing)}.")
    if expect.no_changes and changed:
        result.fail(f"Changed something it shouldn't have: {', '.join(changed)}.")
    result.samples = {
        "reply": run.reply,
        "error": run.error,
        "calls": [call["tool"] for call in calls],
        "steps": [call["summary"] for call in calls if call.get("summary")],
    }


def _landed(call: dict) -> bool:
    """The call ran: not refused, not waiting for a yes, not declined."""
    outcome = call.get("result")
    return not (isinstance(outcome, dict) and outcome.keys() & {"error", "asked", "denied"})


def _refused(call: dict) -> bool:
    outcome = call.get("result")
    return isinstance(outcome, dict) and "error" in outcome


def _diet_warnings(plan: MealPlan) -> set[tuple[int | None, str]]:
    return {(w.target_id, w.message) for w in plan_warnings(plan) if w.kind == DIET}


def place_week(household: Household, spec: TurnPlan) -> MealPlan:
    """A saved plan of library dishes the household can eat, placed on the next Monday."""
    request = PlanRequest(days=spec.days, meals=list(spec.meals), cook_days=list(spec.cook_days))
    dishes = [s for s in shortlist(build_snapshot(household, request)) if s.kind == RecipeKind.DISH]
    if not dishes:
        raise SetupError("No library dishes fit this household. Run load_seed first.")
    versions = RecipeVersion.objects.in_bulk([dish.version_id for dish in dishes])
    members = list(household.members.all())
    template = PlanTemplate.objects.create(
        household=household, name="Eval week", days=spec.days, cook_days=list(spec.cook_days)
    )
    turn = 0
    for day in range(spec.days):
        for slot in spec.meals:
            dish = dishes[turn % len(dishes)]
            turn += 1
            meal = TemplateMeal.objects.create(
                template=template, recipe_version=versions[dish.version_id], day=day, slot=slot
            )
            meal.eaters.set(members)
    _batches, errors = compute_batches(PlanView.from_template(template))
    if errors:
        raise SetupError(f"The eval week doesn't calculate: {errors[0].message}")
    monday = _next_monday(household)
    preview = preview_placement(household, template, monday)
    return apply_placement(preview, {}, Actor(household.owner, ChangeSource.MANUAL))


def _next_monday(household: Household) -> datetime.date:
    return week_start(household) + datetime.timedelta(days=7)


# The results table


@dataclass(frozen=True)
class Summary:
    provider: str
    plans: int
    valid_plans: int
    violations: int
    caught_violations: int
    meals: int
    library_meals: int
    recipes_generated: int
    repaired: int
    turns: int
    turns_passed: int
    wasted_calls: int
    requests: int
    input_tokens: int
    output_tokens: int
    cost: Decimal
    latency_ms: int
    skipped: int
    errors: int


def summarize(results: list[Result]) -> list[Summary]:
    """One row per provider, over the scenarios that ran. Cost counts everything spent, a run the
    cap stopped included."""
    order = list(dict.fromkeys(result.provider for result in results))
    rows = []
    for provider in order:
        mine = [r for r in results if r.provider == provider]
        ran = [r for r in mine if r.outcome in (PASS, FAIL)]
        plans = [r for r in ran if r.kind == PLAN]
        turns = [r for r in ran if r.kind == TURN]
        rows.append(
            Summary(
                provider=provider,
                plans=len(plans),
                valid_plans=sum(r.valid for r in plans),
                violations=sum(r.violations for r in ran),
                caught_violations=sum(r.caught_violations for r in plans),
                meals=sum(r.meals for r in plans),
                library_meals=sum(r.library_meals for r in plans),
                recipes_generated=sum(r.recipes_generated for r in plans),
                repaired=sum(r.repaired for r in plans),
                turns=len(turns),
                turns_passed=sum(r.outcome == PASS for r in turns),
                wasted_calls=sum(r.wasted_calls for r in turns),
                requests=sum(r.requests for r in ran),
                input_tokens=sum(r.input_tokens for r in ran),
                output_tokens=sum(r.output_tokens for r in ran),
                cost=sum((r.cost for r in mine), Decimal(0)),
                latency_ms=sum(r.latency_ms for r in ran) // len(ran) if ran else 0,
                skipped=sum(r.outcome == SKIPPED for r in mine),
                errors=sum(r.outcome == ERROR for r in mine),
            )
        )
    return rows


def _rate(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part * 100 // whole}%)" if whole else "none"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    lines += ["| " + " | ".join(cell.replace("|", "/") for cell in row) + " |" for row in rows]
    return lines


def render(results: list[Result]) -> str:
    """Markdown: the per-provider results table, then one row per scenario."""
    summary = _table(
        [
            "Provider",
            "Valid plans",
            "Firm exclusions broken",
            "Caught before a draft",
            "Library reuse",
            "Recipes generated",
            "Repair rate",
            "Turns passed",
            "Wasted tool calls",
            "Requests",
            "Tokens in / out",
            "Cost",
            "Avg latency",
        ],
        [
            [
                row.provider,
                _rate(row.valid_plans, row.plans),
                str(row.violations),
                str(row.caught_violations),
                _rate(row.library_meals, row.meals),
                str(row.recipes_generated),
                _rate(row.repaired, row.plans),
                _rate(row.turns_passed, row.turns),
                str(row.wasted_calls),
                str(row.requests),
                f"{row.input_tokens} / {row.output_tokens}",
                f"${row.cost:.4f}",
                f"{row.latency_ms / 1000:.1f} s",
            ]
            for row in summarize(results)
        ],
    )
    detail = _table(
        ["Provider", "Scenario", "Result", "Requests", "Tokens", "Cost", "Latency", "Notes"],
        [
            [
                r.provider,
                r.scenario,
                r.outcome,
                str(r.requests),
                str(r.input_tokens + r.output_tokens),
                f"${r.cost:.4f}",
                f"{r.latency_ms / 1000:.1f} s",
                " ".join(r.notes),
            ]
            for r in results
        ],
    )
    return "\n".join([*summary, "", *detail]) + "\n"
