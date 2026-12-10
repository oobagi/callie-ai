"""The plan page for saved plans, drafts, and dated plans, with manual edits, Undo, and History
(#59, #37; docs/library.md#editing, docs/data.md#plan-history).

Saved plans and drafts live at /plans/<id>/, dated plans at /plans/dated/<id>/. Both pages
show the same Meals, Prep, and Groceries tabs and the History panel. Every edit goes through
planning/services/edits.py with the plan revision the page showed, so a stale form is refused:
it keeps what was entered and says "Plan changed, redo the edit." Changes apply right away and the
plan recalculates in the same transaction.

An edit popup is one URL. plan_edit.js loads it into the page with htmx as a dialog (desktop) or a
sheet (phones); without script the same URL is a plain page with the form.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles import finders
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST

from accounts.forms import format_amount, serving_label
from accounts.scoping import StaleRevision, get_for_household_or_404, get_household
from catalog.models import Category, OwnedEquipment, RecipeVersion
from catalog.services.recipes import RecipeFilters, Show, recipe_list
from planning import forms
from planning.models import ChangeSource, MealPlan, MealSlot, PlanState
from planning.services import library
from planning.services.batches import PlanValidationError, PlanView, compute_batches
from planning.services.edits import (
    AddCookDay,
    ChangeEaters,
    ChangeRecipe,
    ChangeServings,
    DeleteMeal,
    EditError,
    MoveMeal,
    NothingToUndo,
    undo,
)
from planning.services.edits import apply_edit as _apply_edit
from planning.services.placement import remove_plan
from planning.services.prep import compute_prep
from planning.services.shopping import grocery_estimate
from planning.services.warnings import (
    ADD_COOK_DAY,
    ASK_CALLIE,
    DIET,
    EDIT_EQUIPMENT,
    EDIT_MEAL,
    plan_warnings,
)
from planning.views import (
    OPEN_PLAN,
    UNDO_EDIT,
    WARNING_LABELS,
    _actor,
    _page,
    _range_label,
    _template_or_404,
    _toasts,
)
from rotation.models import RotationEntry
from rotation.services.weeks import household_today

SAVED = "saved"
DATED = "dated"
SLOT_ORDER = {slot: index for index, slot in enumerate(MealSlot.values)}
HISTORY_SHOWN = 3
STALE = "Plan changed, redo the edit."
RECIPE_FILTERS = [
    (Show.ALL, "All"),
    (Show.FAVORITES, "Favorites"),
    (Show.MINE, "My recipes"),
    (Show.QUICK, "Under 30 min"),
    (Show.FREEZES, "Freezes well"),
]
MEAL_ACTIONS = ("recipe", "servings", "eaters", "move", "delete")


# ---------- Which plan ----------


class Page:
    """A dated plan, saved plan, or draft, and how its page names days and builds URLs."""

    def __init__(self, plan, household):
        self.plan = plan
        self.household = household
        self.dated = isinstance(plan, MealPlan)
        self.kind = DATED if self.dated else SAVED

    @property
    def name(self):
        return self.plan.name or "Plan"

    @property
    def removed(self):
        return self.dated and self.plan.state == PlanState.REMOVED

    def url(self, action="", *args):
        prefix = "dated_plan" if self.dated else "plan"
        name = f"planning:{prefix}_{action}" if action else f"planning:{prefix}"
        return reverse(name, args=[self.plan.pk, *args])

    def days(self):
        if self.dated:
            start = self.plan.start_date
            return [start + datetime.timedelta(days=n) for n in range(self.plan.days)]
        return list(range(self.plan.days))

    @property
    def cook_days(self):
        return sorted(self.plan.cook_dates if self.dated else self.plan.cook_days)

    def heading(self, day):
        """The day's title and the line under it: ("Monday", "Nov 16") or ("Day 1", "")."""
        if self.dated:
            return f"{day:%A}", f"{day:%b} {day.day}"
        return f"Day {day + 1}", ""

    def short(self, day):
        """A grid or chip label: "Mon 16" or "Day 1"."""
        return f"{day:%a} {day.day}" if self.dated else f"Day {day + 1}"

    def long(self, day):
        """ "Wed, Nov 18" or "Day 3"."""
        return f"{day:%a, %b} {day.day}" if self.dated else f"Day {day + 1}"

    def where(self, day, slot):
        return f"{self.long(day)} · {MealSlot(slot).label}"

    def key(self, day):
        """A day as form text: an ISO date or a day number."""
        return day.isoformat() if self.dated else str(day)

    def parse(self, text):
        return datetime.date.fromisoformat(text) if self.dated else int(text)

    def long_range(self):
        """ "Mon, Nov 16 to Fri, Nov 20"."""
        return f"{self.long(self.plan.start_date)} to {self.long(self.plan.end_date)}"

    def range_label(self):
        return _range_label(self.plan.start_date, self.plan.end_date) if self.dated else ""

    def subtitle(self):
        if self.dated:
            return self.range_label()
        prefix = "Draft · " if self.plan.is_draft else ""
        return f"{prefix}{self.plan.days} day{'s' if self.plan.days != 1 else ''}"


def _load(request, kind, pk) -> Page:
    household = get_household(request)
    if kind == DATED:
        plan = get_for_household_or_404(MealPlan, household, pk=pk)
    else:
        plan = _template_or_404(household, pk)
    return Page(plan, household)


def _meal_or_404(page, pk):
    meal = (
        page.plan.meals.select_related("recipe_version__recipe")
        .prefetch_related("eaters")
        .filter(pk=pk)
        .first()
    )
    if meal is None:
        raise Http404
    return meal


def _meal_day(page, meal):
    return meal.date if page.dated else meal.day


def _next(request, page):
    """Where to go after an edit: a local `next` (the Planner), else the plan page."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return page.url()


def _go(request, url):
    """Leave a popup: htmx follows HX-Redirect, a plain form follows the redirect."""
    if request.htmx:
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


# ---------- Page ----------


@dataclass(frozen=True)
class Fix:
    label: str
    url: str = ""
    ask: bool = False  # puts the cursor in the Ask Callie dock


@dataclass(frozen=True)
class WarningNote:
    label: str
    text: str
    fixes: tuple = ()


@dataclass(frozen=True)
class MealRow:
    """A meal on a plan page. Without `urls` (the New plan preview) it just opens the recipe."""

    meal: object  # ViewMeal
    eaters_note: str
    where: str = ""
    urls: dict = field(default_factory=dict)
    warnings: tuple = ()

    @property
    def version(self):
        return self.meal.recipe_version

    @property
    def slot_label(self):
        return MealSlot(self.meal.slot).label

    @property
    def pk(self):
        return self.meal.row.pk


@dataclass(frozen=True)
class PlanDay:
    title: str
    sub: str
    meals: list


@dataclass(frozen=True)
class GlanceCookDay:
    label: str
    minutes: int


@dataclass(frozen=True)
class EquipmentTile:
    equipment: object
    image: str
    owned: bool


@dataclass(frozen=True)
class GroceryLine:
    name: str
    amount: Decimal | None
    unit_dimension: str
    checked: bool = False


@dataclass(frozen=True)
class GroceryGroup:
    label: str
    lines: list


@dataclass(frozen=True)
class HistoryRow:
    pk: int
    who: str
    text: str
    when: str
    icon: str

    @property
    def summary(self):
        return self.text[:1].upper() + self.text[1:]


def _join(names):
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def _eaters_note(meal, members):
    """Blank when everyone eats it; "Just you" for the owner alone; else their names."""
    ids = {eater.pk for eater in meal.eaters}
    if not ids or ids == {member.pk for member in members}:
        return ""
    if len(ids) == 1 and next(iter(meal.eaters)).is_owner:
        return "Just you"
    return _join([member.name for member in members if member.pk in ids])


def _fixes(page, meal, warning):
    fixes = []
    for fix in warning.fixes:
        if fix.code == ADD_COOK_DAY and fix.day is not None:
            fixes.append(Fix(fix.label, _with(page.url("cook_day"), day=page.key(fix.day))))
        elif fix.code == EDIT_MEAL:
            fixes.append(Fix(fix.label, _meal_url(page, meal.row.pk, "recipe")))
        elif fix.code == EDIT_EQUIPMENT:
            fixes.append(Fix(fix.label, reverse("accounts:settings")))
        elif fix.code == ASK_CALLIE:
            fixes.append(Fix(fix.label, ask=True))
    return tuple(fixes)


def _with(url, **params):
    return f"{url}?{urlencode(params)}"


def _meal_url(page, meal_pk, action):
    return _with(page.url("meal", meal_pk, action), revision=page.plan.revision)


def _days(page, view, members, warnings):
    by_day = defaultdict(list)
    for meal in view.meals:
        by_day[meal.day].append(meal)
    days = []
    for day in page.days():
        rows = []
        for meal in sorted(
            by_day.get(day, ()), key=lambda m: (SLOT_ORDER.get(m.slot, 9), m.slot_index)
        ):
            notes = tuple(
                WarningNote(WARNING_LABELS.get(w.kind, "Check"), w.message, _fixes(page, meal, w))
                for w in warnings.get(meal.row.pk, ())
            )
            rows.append(
                MealRow(
                    meal=meal,
                    eaters_note=_eaters_note(meal, members),
                    where=page.where(day, meal.slot),
                    urls={action: _meal_url(page, meal.row.pk, action) for action in MEAL_ACTIONS},
                    warnings=notes,
                )
            )
        title, sub = page.heading(day)
        days.append(PlanDay(title, sub, rows))
    return days


def _cook_days(page, prep):
    days = page.cook_days
    one = len(days) <= 1
    return [
        GlanceCookDay(
            label="Cook day" if one else f"{page.short(day)} cook",
            minutes=prep[day].active_min + prep[day].hands_off_min if day in prep else 0,
        )
        for day in days
    ]


@lru_cache(maxsize=64)
def _equipment_image(slug):
    path = f"img/equipment/{slug}.png"
    return path if finders.find(path) else ""


def _equipment(batches, household):
    """Every piece of equipment the plan's batches use (components included), with whether the
    household has it. Sorted by name."""
    seen = {}
    for batch in batches:
        for item in batch.recipe_version.equipment.all():
            seen[item.pk] = item
    owned = set(
        OwnedEquipment.objects.filter(household=household, equipment_id__in=seen).values_list(
            "equipment_id", flat=True
        )
    )
    return [
        EquipmentTile(item, _equipment_image(item.slug), item.pk in owned)
        for item in sorted(seen.values(), key=lambda item: item.name)
    ]


def _groceries(plan, dated=False):
    """A saved plan's estimate for one placement; a dated plan's own shopping lines."""
    labels = dict(Category.choices)
    groups = defaultdict(list)
    if dated:
        lines = plan.shopping_items.select_related("ingredient").order_by("category", "id")
        for item in lines:
            amount = item.user_amount if item.user_amount is not None else item.amount
            name = item.ingredient.name if item.ingredient else item.name
            groups[item.category].append(
                GroceryLine(name, amount, item.unit_dimension, item.checked)
            )
    else:
        for line in grocery_estimate(plan):
            groups[line.category].append(
                GroceryLine(line.ingredient.name, line.amount, line.unit_dimension)
            )
    return [
        GroceryGroup(labels.get(category, category), lines) for category, lines in groups.items()
    ]


def _when(moment, household, today):
    local = moment.astimezone(ZoneInfo(household.timezone))
    clock = local.strftime("%-I:%M %p")
    if local.date() == today:
        return f"Today, {clock}"
    if local.date() == today - datetime.timedelta(days=1):
        return f"Yesterday, {clock}"
    return f"{local:%b} {local.day}, {clock}"


_SOURCES = {
    ChangeSource.CALLIE: ("Callie", "sparkles"),
    ChangeSource.CONNECTED_AGENT: ("Connected agent", "plug"),
    ChangeSource.CALENDAR_CLASH: ("Calendar clash", "calendar-x"),
}


def _person(actor, household, user):
    """Who made a manual change: you, the household's owner by their profile name, or a name."""
    if actor is None or actor.pk == user.pk:
        return "You"
    if actor.pk == household.owner_id:
        owner = household.members.filter(is_owner=True).first()
        if owner:
            return owner.name
    return actor.get_full_name() or "Someone"


def _history(plan, household, user, today):
    rows = []
    for change in plan.changes.select_related("actor").order_by("-created_at", "-id"):
        who, icon = _SOURCES.get(change.source, ("", "user"))
        if change.source == ChangeSource.CONNECTED_AGENT and change.agent:
            who = f"{change.agent} (connected agent)"
        if not who:
            who = _person(change.actor, household, user)
        text = change.summary[:1].lower() + change.summary[1:]
        rows.append(
            HistoryRow(change.pk, who, text, _when(change.created_at, household, today), icon)
        )
    return rows


def _prep_days(page, prep):
    """(label, prep day): a weekday on a dated plan, else the day number ("Day" is added)."""
    return [(page.heading(day)[0] if page.dated else day + 1, prep[day]) for day in sorted(prep)]


def _changes_label(count):
    if not count:
        return "No changes since it was placed"
    return f"{count} change{'s' if count != 1 else ''} since it was placed"


def _render_page(request, page):
    household, plan = page.household, page.plan
    view = PlanView.of(plan)
    members = list(household.members.order_by("position", "pk"))
    batches, _errors = compute_batches(view)
    prep = compute_prep(view)
    today = household_today(household)
    history = _history(plan, household, request.user, today)
    found = plan_warnings(view) if not page.removed else []
    warnings = defaultdict(list)
    for warning in found:
        if warning.target_id is not None:
            warnings[warning.target_id].append(warning)
    context = _page(
        page.name,
        page=page,
        plan=plan,
        template=None if page.dated else plan,
        dated=page.dated,
        removed=page.removed,
        in_rotation=not page.dated and RotationEntry.objects.filter(template=plan).exists(),
        breaks_restrictions=any(w.kind == DIET for w in found),
        confirm_archive=request.GET.get("confirm") == "archive",
        days=_days(page, view, members, warnings),
        people=len({eater.pk for meal in view.meals for eater in meal.eaters}),
        cook_days=_cook_days(page, prep),
        equipment=_equipment(batches, household),
        prep_days=_prep_days(page, prep),
        groceries=_groceries(plan, page.dated),
        history=history[:HISTORY_SHOWN],
        all_history=history,
        can_undo=bool(history) and not page.removed,
        changes_label=_changes_label(len(history)),
        planner_url=_with(reverse("planning:planner"), date=plan.start_date.isoformat())
        if page.dated
        else "",
        toasts=_toasts(request),
    )
    return render(request, "plans/detail.html", context)


@login_required
def saved_plan(request, pk):
    return _render_page(request, _load(request, SAVED, pk))


@login_required
def dated_plan(request, pk):
    return _render_page(request, _load(request, DATED, pk))


# ---------- Edits ----------


def _edit(request, ops, revision):
    """Run `ops` (plan, op) in one transaction: the first plan is checked against `revision`,
    and each later op reads the revision the one before it left. Returns the last change, or an
    error message for the form."""
    actor = _actor(request)
    try:
        with transaction.atomic():
            change = None
            for plan, op in ops:
                change = _apply_edit(plan, op, revision if change is None else plan.revision, actor)
            return change, ""
    except StaleRevision:
        return None, STALE
    except (EditError, PlanValidationError) as error:
        return None, str(error)


def _done(request, page, change, *, undo=True, undo_to=None):
    """The edit's toast. Its Undo reverts the last change, or every change back to `undo_to`
    when one edit made several (Move with Replace)."""
    ref = f"{page.kind}:{page.plan.pk}" + (f":{undo_to.pk}" if undo_to else "")
    tags = f"action-{UNDO_EDIT}-{ref}" if undo else ""
    messages.success(request, change.summary, extra_tags=tags)
    return _go(request, _next(request, page))


@dataclass
class Popup:
    """One edit popup: its title, the form's template, and the submit button."""

    title: str
    body: str
    submit: str = "Save"
    subtitle: str = ""
    own_actions: bool = False  # the body has its own buttons (Move's clash bar)
    context: dict = field(default_factory=dict)


def _render_popup(request, page, popup, form, action_url):
    sheet = (request.POST.get("as") or request.GET.get("as")) == "sheet"
    context = {
        "page": page,
        "plan": page.plan,
        "popup": popup,
        "form": form,
        "action_url": action_url,
        "sheet": sheet,
        "next": request.POST.get("next") or request.GET.get("next") or "",
        "cancel_url": _next(request, page),
        **popup.context,
    }
    if request.htmx and request.method == "POST":
        return render(request, popup.body, context)  # the form again, with its errors
    if request.htmx and request.htmx.target == "picker-results":
        return render(request, "plans/edit/_picker_results.html", context)
    if request.htmx:
        return render(request, "plans/edit/popup.html", context)
    return render(request, "plans/edit/page.html", _page(popup.title, in_page=True, **context))


def _revision(request, page):
    """The revision the page showed: from the link that opened the popup, else the plan's."""
    value = request.GET.get("revision", "")
    return value if value.isdigit() else str(page.plan.revision)


def _form(request, page, form_class, **kwargs):
    if request.method == "POST":
        return form_class(request.POST, **kwargs)
    return form_class(initial={"revision": _revision(request, page)}, **kwargs)


def _stale(form, error, page):
    """Show the error and keep the form; a stale one now carries the current revision, so a
    second Save is a deliberate redo against the plan as it is now."""
    form.add_error(None, error)
    if error == STALE:
        page.plan.refresh_from_db()
        data = form.data.copy()
        data["revision"] = str(page.plan.revision)
        form.data = data


@login_required
def meal_edit(request, pk, meal, action, kind):
    page = _load(request, kind, pk)
    row = _meal_or_404(page, meal)
    if action == "delete":
        if request.method != "POST":
            return HttpResponse(status=405)
        revision = request.POST.get("revision", "")
        _change, error = _edit(request, [(page.plan, DeleteMeal(row))], revision)
        if error:
            messages.error(request, error)
            return _go(request, _next(request, page))
        messages.success(
            request,
            f"Deleted {row.recipe_version.title}",
            extra_tags=f"action-{UNDO_EDIT}-{page.kind}:{page.plan.pk}",
        )
        return _go(request, _next(request, page))
    handler = {
        "recipe": _recipe,
        "servings": _servings,
        "eaters": _eaters,
        "move": _move,
    }.get(action)
    if handler is None:
        raise Http404
    return handler(request, page, row, page.url("meal", row.pk, action))


def _subtitle(page, row):
    day = _meal_day(page, row)
    return f"{row.recipe_version.title} · {page.long(day)} {MealSlot(row.slot).label.lower()}"


def _recipe(request, page, row, url):
    versions = RecipeVersion.objects.visible_to(page.household).filter(sealed=True)
    form = _form(request, page, forms.RecipeForm, versions=versions)
    if request.method == "POST" and form.is_valid():
        op = ChangeRecipe(row, form.cleaned_data["recipe"])
        change, error = _edit(request, [(page.plan, op)], form.cleaned_data["revision"])
        if change:
            return _done(request, page, change)
        _stale(form, error, page)
    show = request.GET.get("show", Show.ALL)
    if show not in Show.CHOICES:
        show = Show.ALL
    query = request.GET.get("q", "").strip()[:100]
    cards = recipe_list(page.household, RecipeFilters(query=query, show=show))
    popup = Popup(
        "Choose a recipe",
        "plans/edit/recipe.html",
        submit="",
        subtitle=_subtitle(page, row),
        context={
            "cards": cards,
            "query": query,
            "show": show,
            "filters": RECIPE_FILTERS,
            "current": row.recipe_version_id,
        },
    )
    return _render_popup(request, page, popup, form, url)


def _portions(members):
    total = sum((m.portion_size for m in members), Decimal(0))
    parts = ", ".join(f"{m.name} {format_amount(m.portion_size)}" for m in members)
    return total, f"Makes {serving_label(total)} ({parts})" if members else ""


def _servings(request, page, row, url):
    form = _form(request, page, forms.ServingsForm)
    eaters = list(row.eaters.order_by("position", "pk"))
    total, makes = _portions(eaters)
    if request.method == "POST" and form.is_valid():
        servings = form.cleaned_data["servings"]
        # The eaters' own total is no override: the meal follows its eaters again.
        if servings is not None and servings == total:
            servings = None
        op = ChangeServings(row, servings)
        change, error = _edit(request, [(page.plan, op)], form.cleaned_data["revision"])
        if change:
            return _done(request, page, change)
        _stale(form, error, page)
    current = row.servings_override if row.servings_override is not None else total
    popup = Popup(
        "Servings",
        "plans/edit/servings.html",
        subtitle=_subtitle(page, row),
        context={"makes": makes, "value": form["servings"].value() or format_amount(current)},
    )
    return _render_popup(request, page, popup, form, url)


def _eaters(request, page, row, url):
    members = page.household.members.order_by("position", "pk")
    form = _form(request, page, forms.EatersForm, members=members)
    if request.method == "POST" and form.is_valid():
        op = ChangeEaters(row, tuple(form.cleaned_data["eaters"]))
        change, error = _edit(request, [(page.plan, op)], form.cleaned_data["revision"])
        if change:
            return _done(request, page, change)
        _stale(form, error, page)
    if form.is_bound:
        picked = {str(value) for value in form.data.getlist("eaters")}
    else:
        picked = {str(eater.pk) for eater in row.eaters.all()}
    people = [(member, str(member.pk) in picked) for member in members]
    total = sum((m.portion_size for m, on in people if on), Decimal(0))
    popup = Popup(
        "Who's eating",
        "plans/edit/eaters.html",
        submit="Done",
        subtitle=_subtitle(page, row),
        context={
            "people": [(m, on, format_amount(m.portion_size)) for m, on in people],
            "servings": format_amount(
                total if row.servings_override is None else row.servings_override
            ),
            "fixed": row.servings_override is not None,
        },
    )
    return _render_popup(request, page, popup, form, url)


@dataclass
class Cell:
    value: str
    where: str
    titles: list = field(default_factory=list)
    clashes: list = field(default_factory=list)  # (plan, meal) already in the slot
    here: bool = False

    @property
    def clash_names(self):
        return ", ".join(meal.recipe_version.title for _plan, meal in self.clashes)


@dataclass
class MoveDay:
    """One day chip and its slot list in the phone Move sheet."""

    key: str
    chip: str
    title: str
    slots: list
    open: bool


def _grid(page, row):
    """Slots x days for the Move popup: this plan's meals, and on a dated plan the household's
    other plans on the same days, so a clash shows before it happens."""
    days = page.days()
    cells = {
        (day, slot): Cell(f"{page.key(day)}|{slot}", page.where(day, slot))
        for slot in MealSlot.values
        for day in days
    }
    meals = [(page.plan, m) for m in page.plan.meals.select_related("recipe_version")]
    if page.dated:
        others = (
            MealPlan.objects.filter(
                household=page.household,
                start_date__lte=page.plan.end_date,
                start_date__gte=page.plan.start_date - datetime.timedelta(days=6),
            )
            .exclude(pk=page.plan.pk)
            .exclude(state=PlanState.REMOVED)
        )
        for other in others:
            meals += [
                (other, m)
                for m in other.meals.select_related("recipe_version").filter(
                    date__gte=page.plan.start_date, date__lte=page.plan.end_date
                )
            ]
    for plan, meal in meals:
        cell = cells.get((_meal_day(page, meal), meal.slot))
        if cell is None:
            continue
        cell.titles.append(meal.recipe_version.title)
        if meal.pk == row.pk and plan.pk == page.plan.pk:
            cell.here = True
        else:
            cell.clashes.append((plan, meal))
    return days, cells


def _move(request, page, row, url):
    days, cells = _grid(page, row)
    choices = [cell.value for cell in cells.values() if not cell.here]
    form = _form(request, page, forms.MoveForm, cells=choices)
    if request.method == "POST" and form.is_valid():
        day_text, slot = form.cleaned_data["cell"].split("|")
        day = page.parse(day_text)
        ops = []
        if form.cleaned_data["on_clash"] == forms.REPLACE:
            # This plan's meals there first: the form's revision is checked on the first edit.
            clashes = sorted(cells[(day, slot)].clashes, key=lambda pm: pm[0].pk != page.plan.pk)
            for plan, meal in clashes:
                ops.append((page.plan if plan.pk == page.plan.pk else plan, DeleteMeal(meal)))
        first, change, error = _replace_and_move(request, page, ops, MoveMeal(row, day, slot), form)
        if change:
            return _done(request, page, change, undo_to=first if first != change else None)
        _stale(form, error, page)
    picked = form["cell"].value() or ""
    rows = [
        (MealSlot(slot).label, [cells[(day, slot)] for day in days]) for slot in MealSlot.values
    ]
    # Phones pick a day first, then a slot: open on the picked slot's day, else the meal's.
    here = _meal_day(page, row)
    open_day = next((d for (d, _s), c in cells.items() if c.value == picked), here)
    phone_days = [
        MoveDay(
            page.key(day),
            page.short(day),
            page.long(day),
            [(MealSlot(slot).label, cells[(day, slot)]) for slot in MealSlot.values],
            day == open_day,
        )
        for day in days
    ]
    if page.dated:
        subtitle = (
            f"Tap a slot. {page.name} runs {page.long(page.plan.start_date)} "
            f"to {page.long(page.plan.end_date)}."
        )
        note = "Showing meals already planned"
    else:
        subtitle = f"Tap a slot in {page.name}."
        kind = "Draft" if page.plan.is_draft else "Saved plan"
        note = f"{kind} · {page.plan.days} day{'s' if page.plan.days != 1 else ''}"
    popup = Popup(
        f"Move {row.recipe_version.title}",
        "plans/edit/move.html",
        submit="",
        subtitle=subtitle,
        own_actions=True,
        context={
            "heads": [page.short(day) for day in days],
            "rows": rows,
            "picked": picked,
            "phone_days": phone_days,
            "meal_title": row.recipe_version.title,
            "from_text": f"From {page.long(here)} {MealSlot(row.slot).label.lower()}."
            + (f" {page.name} runs {page.range_label()}." if page.dated else ""),
            "on_clash": form["on_clash"].value() or forms.KEEP_BOTH,
            "note": note,
        },
    )
    return _render_popup(request, page, popup, form, url)


def _replace_and_move(request, page, deletes, move, form):
    """Delete what's in the target slot (Replace), then move, all in one transaction. Another
    plan's meal is deleted at that plan's current revision; this plan's edits chain from the
    form's revision. Returns this plan's first change, its last (the move), and an error."""
    actor = _actor(request)
    revision = form.cleaned_data["revision"]
    try:
        with transaction.atomic():
            mine = page.plan
            first = None
            for plan, op in deletes:
                if plan is mine:
                    made = _apply_edit(mine, op, mine.revision if first else revision, actor)
                    first = first or made
                else:
                    _apply_edit(plan, op, plan.revision, actor)
            change = _apply_edit(mine, move, mine.revision if first else revision, actor)
            return first or change, change, ""
    except StaleRevision:
        return None, None, STALE
    except (EditError, PlanValidationError) as error:
        return None, None, str(error)


@dataclass(frozen=True)
class CookChoice:
    value: str
    label: str
    taken: bool
    suggested: bool
    feeds: list


def _feeds(page, day):
    """The meals a new cook day on `day` would cook for: from that day until the next cook day."""
    later = [cook for cook in page.cook_days if cook > day]
    until = later[0] if later else None
    rows = []
    for meal in page.plan.meals.select_related("recipe_version").order_by():
        meal_day = _meal_day(page, meal)
        if meal_day >= day and (until is None or meal_day < until):
            rows.append((meal_day, SLOT_ORDER.get(meal.slot, 9), meal))
    rows.sort(key=lambda r: (r[0], r[1], r[2].slot_index))
    return [(page.where(d, m.slot), m.recipe_version.title) for d, _, m in rows]


@login_required
def cook_day(request, pk, kind):
    page = _load(request, kind, pk)
    taken = set(page.cook_days)
    open_days = [day for day in page.days() if day not in taken]
    form = _form(request, page, forms.CookDayForm, days=[page.key(day) for day in open_days])
    if request.method == "POST" and form.is_valid():
        op = AddCookDay(page.parse(form.cleaned_data["day"]))
        change, error = _edit(request, [(page.plan, op)], form.cleaned_data["revision"])
        if change:
            return _done(request, page, change)
        _stale(form, error, page)
    suggested = request.GET.get("day", "")
    picked = form["day"].value() or suggested
    if picked not in {page.key(day) for day in open_days} and open_days:
        picked = page.key(open_days[0])
    choices = [
        CookChoice(
            page.key(day),
            page.short(day),
            day in taken,
            page.key(day) == suggested,
            [] if day in taken else _feeds(page, day),
        )
        for day in page.days()
    ]
    popup = Popup(
        "Add a cook day",
        "plans/edit/cook_day.html",
        submit="Add cook day",
        subtitle="A new batch is cooked that day for these meals.",
        context={
            "choices": choices,
            "picked": picked,
            "rows": max((len(choice.feeds) for choice in choices), default=0),
        },
    )
    return _render_popup(request, page, popup, form, page.url("cook_day"))


# ---------- Undo, History, Remove, Save to library ----------


@require_POST
@login_required
def plan_undo(request, pk, kind):
    page = _load(request, kind, pk)
    try:
        undo(page.plan, request.POST.get("revision", ""), _actor(request))
    except NothingToUndo:
        messages.info(request, "Nothing to undo.")
    except StaleRevision:
        messages.error(request, "Plan changed, reload.")
    except (EditError, PlanValidationError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Undone.")
    return redirect(_next(request, page))


@require_POST
@login_required
def plan_undo_to(request, pk, change, kind):
    """Undo every change back to and including `change` (History's "Undo to here")."""
    page = _load(request, kind, pk)
    if not page.plan.changes.filter(pk=change).exists():
        raise Http404
    actor = _actor(request)
    revision = request.POST.get("revision", "")
    try:
        with transaction.atomic():
            # Undo deletes each change it reverts, newest first, until this one is gone.
            while page.plan.changes.filter(pk=change).exists():
                undo(page.plan, revision, actor)
                revision = page.plan.revision
    except StaleRevision:
        messages.error(request, "Plan changed, reload.")
    except (EditError, PlanValidationError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Undone.")
    return redirect(_next(request, page))


@require_POST
@login_required
def dated_plan_remove(request, pk):
    page = _load(request, DATED, pk)
    try:
        remove_plan(page.plan, _actor(request))
    except MealPlan.DoesNotExist:
        raise Http404 from None
    messages.success(request, f"Removed {page.name}")
    return redirect(_with(reverse("planning:planner"), date=page.plan.start_date.isoformat()))


@require_POST
@login_required
def dated_plan_save(request, pk):
    page = _load(request, DATED, pk)
    try:
        template = library.save_to_library(page.plan, page.name, _actor(request))
    except (EditError, PlanValidationError) as error:
        messages.error(request, str(error))
    else:
        tags = f"action-{OPEN_PLAN}-{template.pk}"
        messages.success(request, f"Saved {template.name} to your library", extra_tags=tags)
    return redirect(page.url())
