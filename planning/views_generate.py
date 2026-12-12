"""New plan: the request form, the run's progress, and the draft preview (#36).

docs/library.md#generate-and-preview. Model calls start only from Generate (or Try again on a
failed run); every other view only reads. Runs start, stop, save, and discard through the AI
services (`ai.runs`, `ai.drafts`); nothing here changes a run or a plan directly.

One page per run, `/generate/<run>/`, shows what the run is doing: progress while it is queued or
running, the draft preview once it is ready, or what went wrong. Runs are found through the
household, so another household's run is a 404.

A plan request has no dates (a plan gets dates when it is placed), but the form picks a date range
so the days read like a week. The start date stays in the session, keyed by run, only for labels.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from accounts.profiles import member_label
from accounts.scoping import Action, get_household
from ai.drafts import DraftNotReady, discard_draft, draft_preview, save_draft
from ai.limits import (
    ONE_JOB,
    TRIAL_PLANS,
    LimitReached,
    one_job_limit,
    plans_used_this_week,
    trial_left,
    trial_plans_limit,
    week_start,
    weekly_plans_limit,
)
from ai.models import ACTIVE_STATES, GenerationRun, RunKind, RunState
from ai.requests import MAX_PROMPT, PlanRequest
from ai.runs import cancel_run, get_run, start_run
from ai.work import WENT_WRONG
from planning.models import MAX_DAYS, ChangeSource, MealSlot, PrepKind
from planning.prep_page import _batch_amount
from planning.services.batches import PlanValidationError
from planning.services.edits import Actor
from planning.services.prep import PrepDay, PrepItem
from planning.views import MealItem
from planning.views_place import WARNING_TITLES
from planning.views_plan import MealRow, _eaters_note, _groceries
from rotation.services.weeks import household_today

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MAIN_SLOTS = [MealSlot.BREAKFAST, MealSlot.LUNCH, MealSlot.DINNER]
STARTS_KEPT = 20
STARTS_KEY = "generate_starts"

# Progress rows. A run shows only its state (queued, then running), so each row is one state.
STEPS = [
    ("Getting your request ready", RunState.QUEUED),
    ("Picking recipes and building the plan", RunState.RUNNING),
    ("Draft ready to review", RunState.READY),
]


def _page(title, **context):
    return {"nav_section": "planner", "page_title": title, **context}


def _actor(request):
    return Actor(request.user, ChangeSource.MANUAL)


def _join(words):
    words = list(words)
    if len(words) <= 2:
        return " and ".join(words)
    return ", ".join(words[:-1]) + f", and {words[-1]}"


def _range_label(start: datetime.date, days: int) -> str:
    end = start + datetime.timedelta(days=days - 1)
    if days == 1:
        return f"{start:%b} {start.day}"
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def _days_label(days: int) -> str:
    return f"{days} day{'s' if days != 1 else ''}"


def _day_label(day: datetime.date) -> str:
    return f"{day:%a}, {day:%b} {day.day}"


# ---------- The request form ----------


class PlanRequestForm(forms.Form):
    """The New plan form. `request_for(household)` turns it into the AI lane's `PlanRequest`.

    Dates are a start and a length (1-7 days). Cook days are weekdays; only the ones inside the
    dates count. Leaving every eater ticked asks for everyone.
    """

    prompt = forms.CharField(
        required=False,
        max_length=MAX_PROMPT,
        strip=True,
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    start = forms.DateField()
    days = forms.IntegerField(min_value=1, max_value=MAX_DAYS)
    meals = forms.MultipleChoiceField(
        choices=MealSlot.choices,
        error_messages={"required": "Pick at least one meal."},
    )
    cook_days = forms.TypedMultipleChoiceField(
        choices=list(enumerate(WEEKDAYS)),
        coerce=int,
        error_messages={"required": "Pick at least one cook day."},
    )
    eaters = forms.TypedMultipleChoiceField(
        coerce=int,
        error_messages={"required": "Pick at least one person."},
    )

    def __init__(self, *args, members=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.members = list(members)
        self.fields["eaters"].choices = [(member.pk, member.name) for member in self.members]

    def clean(self):
        data = super().clean()
        start, days, weekdays = data.get("start"), data.get("days"), data.get("cook_days")
        if start and days and weekdays and not self.relative_cook_days(start, days, weekdays):
            self.add_error("cook_days", "Pick a cook day inside your dates.")
        return data

    @staticmethod
    def relative_cook_days(start, days, weekdays):
        return [
            day
            for day in range(days)
            if (start + datetime.timedelta(days=day)).weekday() in weekdays
        ]

    def plan_request(self) -> PlanRequest:
        data = self.cleaned_data
        eaters = sorted(data["eaters"])
        everyone = sorted(member.pk for member in self.members)
        return PlanRequest(
            days=data["days"],
            meals=[slot for slot in MealSlot.values if slot in data["meals"]],
            eaters=[] if eaters == everyone else eaters,
            cook_days=self.relative_cook_days(data["start"], data["days"], data["cook_days"]),
            prompt=data["prompt"],
        )


def _next_monday(household) -> datetime.date:
    today = household_today(household)
    return today + datetime.timedelta(days=7 - today.weekday())


def _defaults(household, members):
    """A week from next Monday, the household's meals, cook days, and everyone."""
    meals = [slot for slot in MealSlot.values if slot in (household.meals or [])]
    if household.snacks and MealSlot.SNACK not in meals:
        meals.append(MealSlot.SNACK)
    return {
        "prompt": "",
        "start": _next_monday(household),
        "days": MAX_DAYS,
        "meals": meals or [MealSlot.DINNER.value],
        "cook_days": sorted(household.cook_days or [6]),
        "eaters": [member.pk for member in members],
    }


def _initial_from_run(run, household, members, start):
    """The form as it was for `run`, for Edit request."""
    request = run.request or {}
    days = int(request.get("days") or MAX_DAYS)
    cook = request.get("cook_days") or []
    weekdays = sorted({(start + datetime.timedelta(days=day)).weekday() for day in cook})
    return {
        "prompt": request.get("prompt", ""),
        "start": start,
        "days": days,
        "meals": request.get("meals") or [MealSlot.DINNER.value],
        "cook_days": weekdays or sorted(household.cook_days or [6]),
        "eaters": request.get("eaters") or [member.pk for member in members],
    }


@dataclass
class Choice:
    value: object
    label: str
    selected: bool


@dataclass
class FormView:
    """What the New plan page prints: each setting's choices and its one-line summary."""

    form: PlanRequestForm
    start: datetime.date
    days: int
    meals: list[Choice] = field(default_factory=list)
    snacks: Choice | None = None
    snacks_per_day: int = 1
    cook_days: list[Choice] = field(default_factory=list)
    eaters: list[Choice] = field(default_factory=list)

    @property
    def dates_label(self):
        return _range_label(self.start, self.days)

    @property
    def end(self):
        return self.start + datetime.timedelta(days=self.days - 1)

    @property
    def meals_label(self):
        words = [choice.label.lower() for choice in self.meals if choice.selected]
        if self.snacks and self.snacks.selected:
            count = self.snacks_per_day
            words.append(f"{count} snack{'s' if count != 1 else ''}")
        text = ", ".join(words) or "None"
        return text[0].upper() + text[1:]

    @property
    def cook_label(self):
        picked = {choice.value for choice in self.cook_days if choice.selected}
        dates = [
            self.start + datetime.timedelta(days=day)
            for day in range(self.days)
            if (self.start + datetime.timedelta(days=day)).weekday() in picked
        ]
        if len(dates) == 1:
            return _day_label(dates[0])
        return _join(f"{day:%a}" for day in dates) or "Pick a day"

    @property
    def eaters_label(self):
        picked = [choice for choice in self.eaters if choice.selected]
        if len(picked) == len(self.eaters) and len(picked) > 2:
            return "Everyone"
        names = [choice.label for choice in picked]
        if names and names[0] == "You":
            return _join(names)
        return _join(names) or "No one"


def _form_view(form, household, members, user) -> FormView:
    """Read the picked values from the bound data, or from the initial values."""

    def value(name):
        if form.is_bound:
            raw = form.data.getlist(name) if hasattr(form.data, "getlist") else form.data.get(name)
            return raw
        return form.initial.get(name)

    def as_list(name):
        raw = value(name)
        if raw is None:
            return []
        return [str(item) for item in (raw if isinstance(raw, (list, tuple)) else [raw])]

    try:
        start = datetime.date.fromisoformat(str(as_list("start")[0]))
    except IndexError, ValueError:
        start = _next_monday(household)
    try:
        days = min(max(int(as_list("days")[0]), 1), MAX_DAYS)
    except IndexError, ValueError:
        days = MAX_DAYS

    meals = set(as_list("meals"))
    cook = set(as_list("cook_days"))
    eaters = set(as_list("eaters"))
    return FormView(
        form=form,
        start=start,
        days=days,
        meals=[Choice(slot.value, slot.label, slot.value in meals) for slot in MAIN_SLOTS],
        snacks=Choice(MealSlot.SNACK.value, "Snacks", MealSlot.SNACK.value in meals),
        snacks_per_day=max(household.snacks, 1),
        cook_days=[
            Choice(number, name, str(number) in cook) for number, name in enumerate(WEEKDAYS)
        ],
        eaters=[
            Choice(member.pk, member_label(member, user), str(member.pk) in eaters)
            for member in members
        ],
    )


def _remember_start(request, run, start):
    starts = dict(request.session.get(STARTS_KEY) or {})
    starts[str(run.pk)] = start.isoformat()
    request.session[STARTS_KEY] = dict(list(starts.items())[-STARTS_KEPT:])


def _start_for(request, run):
    raw = (request.session.get(STARTS_KEY) or {}).get(str(run.pk))
    try:
        return datetime.date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _active_run(household):
    return household.ai_runs.filter(state__in=ACTIVE_STATES).first()


def _limit_page(request, household, limit: LimitReached, status=429):
    """Already making a plan, or out of plans this week."""
    active = _active_run(household) if limit.limit == ONE_JOB else None
    context = _page(
        "New plan",
        limit=limit,
        busy=limit.limit == ONE_JOB,
        trial=limit.limit == TRIAL_PLANS,
        active=active if active and active.kind == RunKind.NEW_PLAN else None,
        frees_up=_day_label(week_start(household) + datetime.timedelta(days=7)),
        plans_per_week=settings.AI_PLANS_PER_WEEK,
    )
    return render(request, "generate/limit.html", context, status=status)


def _refusal(household):
    """The limit a new plan would hit right now, if any. Reads only."""
    if household.ai_runs.filter(state__in=ACTIVE_STATES).exists():
        return one_job_limit()
    trial = trial_left(household)
    if trial is not None and trial.plans_left <= 0:
        return trial_plans_limit()
    if plans_used_this_week(household) >= settings.AI_PLANS_PER_WEEK:
        return weekly_plans_limit()
    return None


@login_required
def new_plan(request):
    """The New plan form. Generate (POST) is the only thing that starts a paid run."""
    household = get_household(request, Action.EDIT)  # AI plans: Owner or Adult
    members = list(household.members.order_by("position", "pk"))
    if request.method == "POST":
        form = PlanRequestForm(request.POST, members=members)
        if form.is_valid():
            try:
                run = start_run(
                    household, RunKind.NEW_PLAN, form.plan_request(), actor=request.user
                )
            except LimitReached as limit:
                return _limit_page(request, household, limit)
            _remember_start(request, run, form.cleaned_data["start"])
            return redirect("planning:generate_run", run_id=run.pk)
        status = 400
    else:
        refusal = _refusal(household)
        if refusal is not None:
            return _limit_page(request, household, refusal, status=200)
        initial = _defaults(household, members)
        source = request.GET.get("from", "")
        if source.isdigit():
            run = get_run(household, int(source))
            if run.kind != RunKind.NEW_PLAN:
                raise Http404
            start = _start_for(request, run) or initial["start"]
            initial = _initial_from_run(run, household, members, start)
        form = PlanRequestForm(initial=initial, members=members)
        status = 200
    used = plans_used_this_week(household)
    context = _page(
        "New plan",
        view=_form_view(form, household, members, request.user),
        trial=trial_left(household),
        plans_left=max(settings.AI_PLANS_PER_WEEK - used - 1, 0),
        plans_per_week=settings.AI_PLANS_PER_WEEK,
        today=household_today(household),
    )
    return render(request, "generate/new.html", context, status=status)


# ---------- One run: progress, preview, or what went wrong ----------


@dataclass
class Step:
    label: str
    done: bool
    active: bool


def _steps(run) -> list[Step]:
    """Queued is the first row, running the second; a draft ticks all three. A run that ended
    any other way stays on the row it reached, and the page reloads to say what happened."""
    if run.state == RunState.QUEUED:
        current = 0
    elif run.state in (RunState.READY, RunState.ACCEPTED, RunState.DISCARDED):
        current = len(STEPS)
    else:
        current = 1
    return [
        Step(label, done=index < current, active=index == current)
        for index, (label, _state) in enumerate(STEPS)
    ]


def _plan_run(request, run_id) -> tuple:
    household = get_household(request, Action.EDIT)  # AI plans: Owner or Adult
    run = get_run(household, run_id)
    if run.kind != RunKind.NEW_PLAN:
        raise Http404
    return household, run


def _progress_context(run):
    return {
        "run": run,
        "steps": _steps(run),
        "done": run.is_final,
        "stopping": run.cancel_requested and run.is_active,
        "trial": trial_left(run.household),
    }


@login_required
def run_page(request, run_id):
    household, run = _plan_run(request, run_id)
    if run.state == RunState.ACCEPTED and run.draft_id:
        return redirect("planning:plan", pk=run.draft_id)
    if run.is_active:
        context = _page("New plan", **_progress_context(run))
        return render(request, "generate/progress.html", context)
    if run.state == RunState.READY:
        try:
            return _preview(request, household, run)
        except DraftNotReady:
            pass  # the draft is gone; say so below
    context = _page("New plan", run=run, unavailable=run.error == WENT_WRONG)
    return render(request, "generate/ended.html", context)


@login_required
def run_status(request, run_id):
    """The progress rows, polled by htmx. Once the run ends, the page reloads to show the result
    and the returned rows carry no trigger, so polling stops."""
    _household, run = _plan_run(request, run_id)
    response = render(request, "generate/_progress.html", {**_progress_context(run), "poll": True})
    if run.is_final:
        response["HX-Redirect"] = reverse("planning:generate_run", args=[run.pk])
    return response


@login_required
@require_POST
def run_cancel(request, run_id):
    _household, run = _plan_run(request, run_id)
    cancel_run(run)
    return redirect("planning:generate_run", run_id=run.pk)


@login_required
@require_POST
def run_retry(request, run_id):
    """Try again: start a new run with the same request. Only for a failed or cancelled run."""
    household, run = _plan_run(request, run_id)
    if run.state not in (RunState.FAILED, RunState.CANCELLED):
        return redirect("planning:generate_run", run_id=run.pk)
    try:
        retry = start_run(
            household, RunKind.NEW_PLAN, run.request, actor=request.user, retry_of=run
        )
    except LimitReached as limit:
        return _limit_page(request, household, limit)
    start = _start_for(request, run)
    if start:
        _remember_start(request, retry, start)
    return redirect("planning:generate_run", run_id=retry.pk)


@login_required
@require_POST
def run_save(request, run_id):
    _household, run = _plan_run(request, run_id)
    try:
        template = save_draft(run, _actor(request))
    except GenerationRun.DoesNotExist:
        raise Http404 from None
    except PlanValidationError:
        messages.error(request, "This draft has problems to fix first. Edit it, then save.")
        return redirect("planning:generate_run", run_id=run.pk)
    except DraftNotReady as error:
        messages.error(request, str(error))
        return redirect("planning:generate_run", run_id=run.pk)
    messages.success(request, "Saved to your plans")
    return redirect("planning:plan", pk=template.pk)


@login_required
@require_POST
def run_discard(request, run_id):
    _household, run = _plan_run(request, run_id)
    try:
        discard_draft(run, _actor(request))
    except GenerationRun.DoesNotExist:
        raise Http404 from None
    except DraftNotReady as error:
        messages.error(request, str(error))
        return redirect("planning:generate_run", run_id=run.pk)
    messages.success(request, "Draft discarded")
    return redirect("planning:saved_plans")


# ---------- Preview ----------


@dataclass
class PreviewDay:
    number: int
    date: datetime.date | None
    items: list
    rows: list
    is_cook: bool

    @property
    def heading(self):
        return f"{self.date:%A}" if self.date else f"Day {self.number}"

    @property
    def subheading(self):
        return f"{self.date:%b} {self.date.day}" if self.date else ""

    @property
    def short(self):
        return f"{self.date:%a}" if self.date else "Day"

    @property
    def short_number(self):
        return self.date.day if self.date else self.number


@dataclass
class PreviewCookDay:
    label: str
    steps: int
    minutes: int
    frozen_titles: list
    shared: list

    @property
    def frozen(self):
        return _join(self.frozen_titles)

    @property
    def frozen_verb(self):
        return "is" if len(self.frozen_titles) == 1 else "are"


@dataclass
class Check:
    text: str
    action: str = ""
    url: str = ""
    missing_equipment: tuple = ()


def _frozen(preview, cook):
    """Meals from this cook day's batches that get frozen (they have a thaw task)."""
    batches = {(batch.recipe_version.pk, batch.cook_day) for batch in cook.batches}
    return sorted(
        {
            item.meal.recipe_version.title
            for day in preview.prep.values()
            for item in day.tasks
            if item.step is None
            and item.meal is not None
            and (item.batch.recipe_version.pk, item.batch.cook_day) in batches
        }
    )


@dataclass(frozen=True)
class PrepRow:
    """A draft prep task as the Prep tab prints it: `title` names the recipe, and the first step
    of each batch adds how much it makes, as the Prep page does ("Rice bowl (3 servings)")."""

    item: PrepItem
    title: str

    def __getattr__(self, name):
        return getattr(self.item, name)


def _prep_days(preview, units):
    """The draft's prep days for plans/_prep.html, with each batch's servings on its first step."""
    sized = set()
    days = []
    for day in sorted(preview.prep):
        rows = []
        for item in preview.prep[day].tasks:
            batch = item.batch
            title = batch.recipe_version.title
            if item.kind == PrepKind.STEP and id(batch) not in sized:
                sized.add(id(batch))
                title = f"{title} ({_batch_amount(batch, batch.amount, units)})"
            rows.append(PrepRow(item, title))
        days.append((day + 1, PrepDay(tasks=rows)))
    return days


def _slot_label(meal):
    return MealSlot(meal.slot).label if meal.slot in MealSlot.values else meal.slot.title()


def _draft_warning(warning, meal) -> dict:
    """A draft meal's warning for its pill and popup, like the Planner's (views_place
    warning_popup) but with no cook-day fix: a draft isn't on the calendar yet."""
    _where, _, body = warning.message.partition(": ")
    title = meal.recipe_version.title
    ask = f"Help me fix {title} in this draft: {body or warning.message}"
    return {
        "label": "Check",
        "text": warning.message,
        "kind": warning.kind,
        "missing_equipment": warning.missing_equipment,
        "title": WARNING_TITLES.get(warning.kind, "Check this meal"),
        "body": body or warning.message,
        "fix_day": None,
        "ask_url": f"{reverse('ai:callie')}?{urlencode({'q': ask})}",
    }


def _preview(request, household, run, *, start=None, review=None):
    """The preview page. A rotation week's draft (#45) passes its week's `start` and `review`:
    the Approve and Discard URLs that replace Save and Discard."""
    preview = draft_preview(run)
    template = preview.plan
    start = start or _start_for(request, run)
    members = list(household.members.order_by("position", "pk"))
    edit_url = reverse("planning:plan", args=[template.pk])

    def date_of(day):
        return start + datetime.timedelta(days=day) if start else None

    days = []
    for day in preview.days:
        items, rows = [], []
        for entry in day.meals:
            meal = entry.meal
            note = _eaters_note(meal, members, request.user)
            items.append(
                MealItem(
                    meal=meal,
                    title=meal.recipe_version.title,
                    slot_label=_slot_label(meal),
                    eaters=note,
                    warnings=[_draft_warning(w, meal) for w in entry.warnings],
                )
            )
            rows.append(MealRow(meal, note))
        days.append(PreviewDay(day.day + 1, date_of(day.day), items, rows, day.is_cook_day))

    cook_days = []
    for cook in preview.cook_days:
        prep = preview.prep.get(cook.day)
        tasks = prep.tasks if prep else []
        when = date_of(cook.day)
        cook_days.append(
            PreviewCookDay(
                label=_day_label(when) if when else f"Day {cook.day + 1}",
                steps=len(tasks),
                minutes=(prep.active_min + prep.hands_off_min) if prep else 0,
                frozen_titles=_frozen(preview, cook),
                shared=[
                    f"{shared.batch.recipe_version.title} for {_join(shared.used_in)}"
                    for shared in preview.shared_components
                    if shared.batch.cook_day == cook.day
                ],
            )
        )

    checks = []
    for warning in preview.warnings:
        fix = warning.fixes[0] if warning.fixes else None
        checks.append(
            Check(
                warning.equipment_context or warning.message,
                fix.label if fix else "",
                edit_url if fix else "",
                warning.missing_equipment,
            )
        )
    for error in preview.errors:
        checks.append(Check(str(getattr(error, "message", error)), "Edit plan", edit_url))
    for ingredient in preview.new_ingredients:
        checks.append(Check(f"{ingredient.name} is new: check allergens."))

    first_cook = cook_days[0].label if cook_days else ""
    context = _page(
        template.name or "New plan",
        run=run,
        template=template,
        preview=preview,
        dates_label=_range_label(start, template.days) if start else _days_label(template.days),
        days=days,
        grid_columns=len(days),
        cook_days=cook_days,
        first_cook=first_cook,
        checks=checks,
        new_recipes=list(
            dict.fromkeys(
                entry.meal.recipe_version.title
                for day in preview.days
                for entry in day.meals
                if entry.is_new
            )
        ),
        prep_days=_prep_days(preview, household.units),
        groceries=_groceries(template),
        edit_url=edit_url,
        review=review,
        save_url=review["save_url"] if review else reverse("planning:generate_save", args=[run.pk]),
        discard_url=(
            review["discard_url"] if review else reverse("planning:generate_discard", args=[run.pk])
        ),
    )
    return render(request, "generate/preview.html", context)
