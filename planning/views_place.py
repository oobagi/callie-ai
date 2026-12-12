"""Calendar placement (#60, docs/library.md#calendar-placement) and the Planner's meal popups.

`/planner/place/` picks a saved plan or a recipe, then shows a week grid of the meals already
planned with the new ones on top: a saved plan from a start day, or a recipe in one day and meal
slot. Clashes list Keep existing, Replace, and Keep both. `/plans/<pk>/place/` starts with that
saved plan. Opened from a Place button, the same panel loads into a dialog (a sheet on phones);
without script it is its own page.

Placing goes through planning/services/placement.py: the view checks only that the day isn't
past and that the clashes are the ones the person saw. A repeated submit carries the same
placement key, so it places once.

The Planner's clash and warning popups post here too: resolving a clash deletes a meal as a
calendar change in its plan's History, and "Add a cook day" is a plan edit.
"""

from __future__ import annotations

import datetime
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers

from accounts.profiles import member_label
from accounts.scoping import StaleRevision, get_household
from catalog.models import Recipe, RecipeKind
from catalog.services.recipes import RecipeFilters, recipe_list
from planning.models import ChangeSource, Meal, MealPlan, MealSlot, PlanState, PlanTemplate
from planning.services import placement
from planning.services.batches import PlanValidationError
from planning.services.edits import Actor, AddCookDay, DeleteMeal, EditError, apply_edit
from planning.services.warnings import ADD_COOK_DAY, DIET, EQUIPMENT, FRIDGE_LIFE
from rotation.services.weeks import household_today, week_start

DAY = datetime.timedelta(days=1)
SLOTS = list(MealSlot)
PLAN_TAB, RECIPE_TAB = "plan", "recipe"
# Toast tags read by planning.views._toasts: View and Undo, or View only after a Replace (its
# Undo is in the other plan's History).
PLACED, PLACED_VIEW = "placed", "placedview"
RESTORE = "restore"  # Remove from planner's Undo when the meal was its plan's last one (#195)
WARNING_TITLES = {
    DIET: "Breaks a diet rule",
    FRIDGE_LIFE: "Past its fridge life",
    EQUIPMENT: "Needs equipment you don't have",
}
RECIPES_SHOWN = 40


def _date(value):
    try:
        date = datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None
    if date and not datetime.MINYEAR < date.year < datetime.MAXYEAR - 1:
        return None
    return date


def _range(start: datetime.date, end: datetime.date) -> str:
    """'Nov 23–27', 'Nov 30–Dec 4', or 'Fri, Nov 20' for one day."""
    if start == end:
        return f"{start:%a, %b} {start.day}"
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def _long(day: datetime.date) -> str:
    return f"{day:%a, %b} {day.day}"


def _week_word(monday: datetime.date, today: datetime.date) -> str:
    gap = (monday - week_start(today)).days // 7
    sunday = monday + 6 * DAY
    word = {0: "This week", 1: "Next week", -1: "Last week"}.get(gap)
    span = (
        f"{monday:%b} {monday.day}-{sunday.day}"
        if monday.month == sunday.month
        else (f"{monday:%b} {monday.day}-{sunday:%b} {sunday.day}")
    )
    return f"{word} · {span}" if word else span


def _amount(value: Decimal) -> str:
    """1.75 as '1¾'."""
    whole, part = divmod(Decimal(value), 1)
    glyph = {Decimal("0.25"): "¼", Decimal("0.5"): "½", Decimal("0.75"): "¾"}.get(part.normalize())
    if not part:
        return str(int(whole))
    if glyph:
        return f"{int(whole) or ''}{glyph}"
    return f"{Decimal(value).normalize()}"


def _in_dialog(request) -> bool:
    """The panel is in the Place dialog over another page, not on its own page."""
    if not request.htmx:
        return False
    return urlsplit(request.htmx.current_url or "").path != request.path


def _next_url(request, fallback: str) -> str:
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return fallback


# ---------- Panel data ----------


@dataclass
class Cell:
    date: datetime.date
    slot: str
    existing: list = field(default_factory=list)
    new: list = field(default_factory=list)
    clash: bool = False
    past: bool = False
    picked: bool = False
    url: str = ""


@dataclass
class Column:
    date: datetime.date
    is_today: bool
    past: bool
    picked: bool
    lands: bool
    has_meals: bool
    cook: bool
    url: str


@dataclass
class ClashRow:
    key: str
    date: datetime.date
    slot_label: str
    new: str
    existing: str
    plans: str
    choice: str


@dataclass
class DayRow:
    """One placement day on phones: each slot's meal already there and the new one."""

    date: datetime.date
    slots: list = field(default_factory=list)


def _week_meals(household, monday):
    """Titles of meals already placed this week, by date and slot, and each plan's cook days."""
    sunday = monday + 6 * DAY
    found = defaultdict(list)
    rows = (
        Meal.objects.filter(plan__household=household, date__gte=monday, date__lte=sunday)
        .exclude(plan__state=PlanState.REMOVED)
        .select_related("recipe_version")
        .order_by("date", "slot", "slot_index", "id")
    )
    for row in rows:
        found[(row.date, row.slot)].append(row.recipe_version.title)
    cook = set()
    for dates in (
        MealPlan.objects.filter(household=household)
        .exclude(state=PlanState.REMOVED)
        .filter(start_date__lte=sunday, start_date__gte=monday - 7 * DAY)
        .values_list("cook_dates", flat=True)
    ):
        cook.update(day for day in dates or () if monday <= day <= sunday)
    return found, cook


@dataclass
class Picked:
    """What the person has picked so far, read from the query string or the form."""

    tab: str
    template: PlanTemplate | None = None
    recipe: Recipe | None = None
    start: datetime.date | None = None
    slot: str | None = None
    week: datetime.date | None = None

    @property
    def source(self):
        return self.template or self.recipe

    def params(self, **change) -> dict:
        values = {
            "plan": self.template.pk if self.template else None,
            "recipe": self.recipe.pk if self.recipe else None,
            "start" if self.template else "date": self.start.isoformat() if self.start else None,
            "slot": self.slot,
            "week": self.week.isoformat() if self.week else None,
        }
        values.update(change)
        return {key: value for key, value in values.items() if value}


def _templates(household):
    return PlanTemplate.objects.filter(
        household=household, is_hidden=False, is_draft=False, is_archived=False
    )


def _recipes(household):
    return Recipe.objects.visible_to(household).filter(kind__in=[RecipeKind.DISH, RecipeKind.SNACK])


def _read(request, household, today, data, pk=None) -> Picked:
    """The source and days from `data` (GET or POST). 404 for another household's source."""
    tab = data.get("tab") or (RECIPE_TAB if data.get("recipe") else PLAN_TAB)
    picked = Picked(tab=tab if tab in (PLAN_TAB, RECIPE_TAB) else PLAN_TAB)
    plan_pk = pk or data.get("plan")
    if plan_pk:
        try:
            picked.template = _templates(household).get(pk=int(plan_pk))
        except ValueError, PlanTemplate.DoesNotExist:
            raise Http404("Plan not found.") from None
        picked.tab = PLAN_TAB
        start = _date(data.get("start")) or _date(data.get("date"))
        picked.start = start if start and start >= today else week_start(today) + 7 * DAY
    elif data.get("recipe"):
        try:
            recipe = _recipes(household).get(pk=int(data["recipe"]))
        except ValueError, Recipe.DoesNotExist:
            raise Http404("Recipe not found.") from None
        if recipe.current_version_for(household) is None:
            raise Http404("Recipe not found.")
        picked.recipe = recipe
        picked.tab = RECIPE_TAB
        date = _date(data.get("date"))
        picked.start = date if date and date >= today else today
        slot = data.get("slot")
        picked.slot = slot if slot in MealSlot.values else None
    week = _date(data.get("week"))
    picked.week = week_start(week or picked.start or _date(data.get("date")) or today)
    return picked


def _cells(picked, preview, existing, monday, today, url):
    new = defaultdict(list)
    clashes = set()
    if preview:
        for meal in preview.meals:
            new[(meal.day, meal.slot)].append(meal.recipe_version.title)
        clashes = {(clash.date, clash.slot) for clash in preview.clashes}
    rows = []
    for slot in SLOTS:
        row = []
        for offset in range(7):
            day = monday + offset * DAY
            past = day < today
            if picked.template:
                link = "" if past else url(start=day.isoformat())
                chosen = False
            else:
                link = "" if past else url(date=day.isoformat(), slot=slot.value)
                chosen = picked.start == day and picked.slot == slot.value
            row.append(
                Cell(
                    date=day,
                    slot=slot.value,
                    existing=existing.get((day, slot.value), []),
                    new=new.get((day, slot.value), []),
                    clash=(day, slot.value) in clashes,
                    past=past,
                    picked=chosen,
                    url=link,
                )
            )
        rows.append((slot, row))
    return rows


def _clash_rows(preview, choices) -> list[ClashRow]:
    rows = []
    clashes = sorted(
        preview.clashes if preview else (),
        key=lambda clash: (clash.date, SLOTS.index(clash.slot), clash.slot_index),
    )
    for clash in clashes:
        plans = {meal.plan.name for meal in clash.existing}
        rows.append(
            ClashRow(
                key=clash.key,
                date=clash.date,
                slot_label=MealSlot(clash.slot).label,
                new=", ".join(meal.recipe_version.title for meal in clash.new),
                existing=", ".join(meal.recipe_version.title for meal in clash.existing),
                plans=", ".join(sorted(plans)),
                choice=choices.get(clash.key, placement.KEEP_BOTH),
            )
        )
    return rows


def _day_rows(preview, picked, existing_by_day, url) -> list[DayRow]:
    """The placement's days for phones: each slot's existing titles and new ones."""
    if not preview:
        if picked.recipe and picked.start:
            days = [picked.start]
        else:
            return []
    else:
        days = sorted({meal.day for meal in preview.meals} | {picked.start})
    new = defaultdict(list)
    for meal in preview.meals if preview else ():
        new[(meal.day, meal.slot)].append(meal.recipe_version.title)
    clashes = {(clash.date, clash.slot) for clash in preview.clashes} if preview else set()
    rows = []
    for day in days:
        row = DayRow(day)
        for slot in SLOTS:
            row.slots.append(
                {
                    "slot": slot,
                    "existing": existing_by_day.get((day, slot.value), []),
                    "new": new.get((day, slot.value), []),
                    "clash": (day, slot.value) in clashes,
                    "picked": bool(picked.recipe) and picked.slot == slot.value,
                    "url": url(date=day.isoformat(), slot=slot.value) if picked.recipe else "",
                }
            )
        rows.append(row)
    return rows


def _existing_for(household, days):
    found = defaultdict(list)
    rows = (
        Meal.objects.filter(plan__household=household, date__in=days)
        .exclude(plan__state=PlanState.REMOVED)
        .select_related("recipe_version")
        .order_by("date", "slot", "slot_index", "id")
    )
    for row in rows:
        found[(row.date, row.slot)].append(row.recipe_version.title)
    return found


def _servings(household, user):
    members = list(household.members.all())
    total = sum((member.portion_size for member in members), Decimal(0))
    parts = ", ".join(
        f"{member_label(member, user)} {_amount(member.portion_size)}" for member in members
    )
    return members, f"Makes {_amount(total)} serving{'s' if total != 1 else ''} ({parts})"


def _choose_context(request, household, picked, today, base_url):
    """The first step: a saved plan, or a recipe found by name."""
    query = (request.GET.get("q") or "").strip()[:80]
    cards = [
        card
        for card in recipe_list(household, RecipeFilters(query=query))
        if card.recipe.kind != RecipeKind.COMPONENT
    ]
    date = _date(request.GET.get("date"))
    keep = {"date": date.isoformat()} if date and date >= today else {}
    next_url = _next_url(request, "")
    if next_url:
        keep["next"] = next_url
    return {
        "choosing": True,
        "templates": [
            (template, f"{base_url}?{urlencode({'plan': template.pk, **keep})}")
            for template in _templates(household).order_by("-is_favorite", "name")
        ],
        "cards": [
            (card, f"{base_url}?{urlencode({'recipe': card.recipe.pk, **keep})}")
            for card in cards[:RECIPES_SHOWN]
        ],
        "more_recipes": max(len(cards) - RECIPES_SHOWN, 0),
        "query": query,
        "tab": picked.tab,
        "keep": keep,
    }


def _panel_context(request, household, picked, today, base_url, *, choices=None, key=None):
    """Everything the panel shows for `picked`, with a fresh preview."""
    next_url = _next_url(request, reverse("planning:planner"))

    def url(**change):
        return f"{base_url}?{urlencode({**picked.params(**change), 'next': next_url})}"

    context = {
        "picked": picked,
        "base_url": base_url,
        "next_url": next_url,
        "in_dialog": _in_dialog(request),
        "action_url": f"{base_url}?{urlencode({'next': next_url})}",
    }
    if picked.source is None:
        context.update(_choose_context(request, household, picked, today, base_url))
        return context

    preview = error = None
    can_preview = picked.template is not None or picked.slot is not None
    if can_preview:
        try:
            preview = placement.preview_placement(
                household, picked.source, picked.start, picked.slot, placement_key=key
            )
        except (placement.PlacementError, PlanValidationError) as exc:
            error = str(exc) or "This can't be placed."
    monday = picked.week
    existing, cook = _week_meals(household, monday)
    landing = {meal.day for meal in preview.meals} if preview else set()
    columns = []
    for offset in range(7):
        day = monday + offset * DAY
        past = day < today
        if picked.template:
            link = "" if past else url(start=day.isoformat())
        else:
            link = "" if past else url(date=day.isoformat())
        columns.append(
            Column(
                date=day,
                is_today=day == today,
                past=past,
                picked=day == picked.start,
                lands=day in landing,
                has_meals=any(existing.get((day, slot.value)) for slot in SLOTS),
                cook=day in cook,
                url=link,
            )
        )
    days = sorted({meal.day for meal in preview.meals} | {picked.start}) if preview else []
    clash_rows = _clash_rows(preview, choices or {})
    clash_plans = sorted({name for row in clash_rows for name in row.plans.split(", ")})
    if preview:
        name = preview.name
    elif picked.template:
        name = picked.template.name
    else:
        name = picked.recipe.current_version_for(household).title
    context.update(
        preview=preview,
        error=error,
        name=name,
        columns=columns,
        rows=_cells(picked, preview, existing, monday, today, url),
        day_rows=_day_rows(
            preview,
            picked,
            _existing_for(household, days or ([picked.start] if picked.start else [])),
            url,
        ),
        clash_rows=clash_rows,
        clash_plans=", ".join(clash_plans),
        warnings=preview.warnings if preview else [],
        week_label=_week_word(monday, today),
        prev_url=url(week=(monday - 7 * DAY).isoformat()),
        next_week_url=url(week=(monday + 7 * DAY).isoformat()),
        range_label=(
            f"{_long(preview.start)} to {_long(preview.start + (preview.days - 1) * DAY)}"
            if preview and preview.days > 1
            else (_long(preview.start) if preview else "")
        ),
        placement_key=preview.placement_key if preview else "",
        revision=preview.revision if preview and preview.revision is not None else "",
        seen=_seen(preview) if preview else "",
        days_label=(
            f"{picked.template.days} day{'s' if picked.template.days != 1 else ''}"
            if picked.template
            else ""
        ),
    )
    if picked.recipe:
        members, servings = _servings(household, request.user)
        context.update(members=members, servings=servings)
    return context


def _seen(preview) -> str:
    """The clashes a preview showed, so a submit can tell if the calendar moved since."""
    return ";".join(
        f"{clash.key}={','.join(str(row.pk) for row in clash.existing)}"
        for clash in preview.clashes
    )


def _render(request, context, status=200):
    if request.htmx:
        # htmx swaps only 2xx responses, so a refused submit comes back as 200 in the dialog.
        return render(request, "planning/place/_panel.html", context)
    return render(request, "planning/place/page.html", context, status=status)


def _place(request, pk=None):
    household = get_household(request)
    today = household_today(household)
    base_url = reverse("planning:plan_place", args=[pk]) if pk else reverse("planning:place")
    if request.method == "POST":
        return _submit(request, household, today, base_url, pk)
    picked = _read(request, household, today, request.GET, pk)
    context = _panel_context(request, household, picked, today, base_url)
    context.update(nav_section="planner", page_title=f"Place {context.get('name') or 'a plan'}")
    return _render(request, context)


def _submit(request, household, today, base_url, pk):
    data = request.POST
    picked = _read(request, household, today, data, pk)
    start = _date(data.get("start") if picked.template else data.get("date"))
    try:
        key = uuid.UUID(data.get("placement_key", ""))
    except ValueError:
        key = None
    choices = {
        name.removeprefix("choice-"): value
        for name, value in data.items()
        if name.startswith("choice-")
    }

    def again(message):
        context = _panel_context(
            request, household, picked, today, base_url, choices=choices, key=key
        )
        context.update(nav_section="planner", page_title=f"Place {context.get('name', '')}")
        context["error"] = message
        return _render(request, context, status=422)

    if picked.source is None or key is None:
        return again("Pick a plan or a recipe first.")
    if start is None or start < today:
        return again("Pick today or a later day.")
    if picked.recipe and not picked.slot:
        return again("Pick a meal slot.")
    actor = Actor(request.user, ChangeSource.MANUAL)
    done = MealPlan.objects.filter(household=household, placement_key=key).first()
    try:
        preview = placement.preview_placement(
            household, picked.source, start, picked.slot, placement_key=key
        )
        if done is None:
            revision = "" if preview.revision is None else str(preview.revision)
            if data.get("seen", "") != _seen(preview) or data.get("revision", "") != revision:
                return again("The calendar changed. Check the meals and place again.")
        plan = placement.apply_placement(preview, choices, actor)
    except (placement.PlacementError, PlanValidationError) as exc:
        return again(str(exc))
    except StaleRevision:
        return again("The calendar changed. Check the meals and place again.")

    # After a Replace the toast has View only: that Undo is in the other plan's History.
    replaced = done is None and placement.REPLACE in choices.values()
    tag = PLACED_VIEW if replaced else PLACED
    messages.success(
        request,
        f"Placed on {_range(plan.start_date, plan.end_date)}",
        extra_tags=f"action-{tag}-{plan.pk}",
    )
    target = _next_url(
        request,
        f"{reverse('planning:planner')}?{urlencode({'date': plan.start_date.isoformat()})}",
    )
    if request.htmx:
        response = HttpResponse(status=204)
        response["HX-Redirect"] = target
        return response
    return redirect(target)


@vary_on_headers("HX-Request")
@login_required
def place(request):
    """`/planner/place/`: pick a saved plan or a recipe, then where it goes."""
    return _place(request)


@vary_on_headers("HX-Request")
@login_required
def plan_place(request, pk):
    """`/plans/<pk>/place/`: place this saved plan."""
    return _place(request, pk)


@require_POST
@login_required
def unplace(request, pk):
    """The placed toast's Undo: take the new dated plan back off the calendar."""
    household = get_household(request)
    plan = get_object_or_404(MealPlan, pk=pk, household=household)
    placement.remove_plan(plan, Actor(request.user, ChangeSource.MANUAL))
    messages.success(request, "Placement undone.")
    return redirect(
        _next_url(
            request,
            f"{reverse('planning:planner')}?{urlencode({'date': plan.start_date.isoformat()})}",
        )
    )


# ---------- Planner popups ----------


def warning_popup(warning, label: str, meal) -> dict:
    """A meal warning for the Planner's pill and its popup: title, body, and fixes."""
    _where, _, body = warning.message.partition(": ")
    fix_day = next((fix.day for fix in warning.fixes if fix.code == ADD_COOK_DAY), None)
    title = meal.recipe_version.title
    ask = f"Help me fix {title} on {_long(meal.date)}: {body or warning.message}"
    return {
        "label": label,
        "text": warning.message,
        "kind": warning.kind,
        "missing_equipment": warning.missing_equipment,
        "title": WARNING_TITLES.get(warning.kind, "Check this meal"),
        "body": body or warning.message,
        "fix_day": fix_day,
        "ask_url": f"{reverse('ai:callie')}?{urlencode({'q': ask})}",
    }


def _clash_order(meal):
    return (meal.plan.created_at, meal.plan_id, meal.slot_index, meal.pk)


def clash_partners(meals) -> dict[int, tuple[list, list]]:
    """For each meal in a slot shared by two plans (Keep both): (existing, new) meals.

    Existing are the first-placed plan's meals in that date and slot; new are the rest.
    `meals` need `plan` loaded.
    """
    by_slot = defaultdict(list)
    for meal in meals:
        by_slot[(meal.date, meal.slot)].append(meal)
    found = {}
    for rows in by_slot.values():
        if len({meal.plan_id for meal in rows}) < 2:
            continue
        rows = sorted(rows, key=_clash_order)
        first = rows[0].plan_id
        pair = (
            [meal for meal in rows if meal.plan_id == first],
            [meal for meal in rows if meal.plan_id != first],
        )
        for meal in rows:
            found[meal.pk] = pair
    return found


def _back_to_planner(request, meal):
    return redirect(
        _next_url(
            request, f"{reverse('planning:planner')}?{urlencode({'date': meal.date.isoformat()})}"
        )
    )


def _household_meal(request, pk):
    household = get_household(request)
    return get_object_or_404(
        Meal.objects.select_related("plan", "recipe_version").exclude(
            plan__state=PlanState.REMOVED
        ),
        pk=pk,
        plan__household=household,
    )


def slot_meals(meal) -> tuple[list[Meal], list[Meal]]:
    """The meals sharing `meal`'s date and slot across plans: (existing, new), as the Planner
    shows them (`clash_partners`)."""
    rows = (
        Meal.objects.filter(
            plan__household_id=meal.plan.household_id, date=meal.date, slot=meal.slot
        )
        .exclude(plan__state=PlanState.REMOVED)
        .select_related("plan", "recipe_version")
    )
    return clash_partners(rows).get(meal.pk, ([], []))


@require_POST
@login_required
def resolve_clash(request, pk):
    """The Planner's clash popup: Keep existing drops the later meals, Replace drops the first,
    Keep both changes nothing. Each drop is a calendar change in that plan's History."""
    meal = _household_meal(request, pk)
    choice = request.POST.get("choice")
    if choice not in placement.CHOICES:
        messages.error(request, "Choose what to do with this slot.")
        return _back_to_planner(request, meal)
    existing, new = slot_meals(meal)
    if choice == placement.KEEP_BOTH or not new:
        return _back_to_planner(request, meal)
    drop = new if choice == placement.KEEP_EXISTING else existing
    actor = Actor(request.user, ChangeSource.CALENDAR_CLASH)
    seen = set(request.POST.getlist("seen"))
    if {str(row.pk) for row in existing + new} != seen:
        messages.error(request, "That slot changed. Check it again.")
        return _back_to_planner(request, meal)
    try:
        for row in drop:
            plan = MealPlan.objects.get(pk=row.plan_id)
            apply_edit(plan, DeleteMeal(row.pk), plan.revision, actor)
    except (EditError, StaleRevision, PlanValidationError) as exc:
        messages.error(request, str(exc) or "Plan changed, reload.")
        return _back_to_planner(request, meal)
    names = ", ".join(row.recipe_version.title for row in drop)
    messages.success(request, f"Removed {names}.")
    return _back_to_planner(request, meal)


@require_POST
@login_required
def add_cook_day(request, pk):
    """The fridge life popup's fix: add a cook day to the meal's plan."""
    meal = _household_meal(request, pk)
    day = _date(request.POST.get("day"))
    plan = meal.plan
    if day is None or not plan.start_date <= day <= plan.end_date:
        messages.error(request, "Pick a day inside the plan.")
        return _back_to_planner(request, meal)
    try:
        apply_edit(
            plan,
            AddCookDay(day),
            request.POST.get("revision", ""),
            Actor(request.user, ChangeSource.MANUAL),
        )
    except StaleRevision:
        messages.error(request, "Plan changed, reload.")
    except (EditError, PlanValidationError) as exc:
        messages.error(request, str(exc) or "That cook day can't be added.")
    else:
        messages.success(request, f"Cook day added on {_long(day)}.")
    return _back_to_planner(request, meal)


# ---------- Remove from planner (#195) ----------


@require_POST
@login_required
def remove_meal(request, pk):
    """Remove from planner: this meal only, with an Undo toast. A plan's last meal takes the
    plan off the calendar (placement.remove_meal)."""
    from planning.views import UNDO_EDIT  # views imports this module

    meal = _household_meal(request, pk)
    try:
        removal = placement.remove_meal(
            meal, request.POST.get("revision", ""), Actor(request.user, ChangeSource.MANUAL)
        )
    except StaleRevision:
        messages.error(request, "Plan changed, reload.")
    except (EditError, PlanValidationError) as exc:
        messages.error(request, str(exc) or "That meal can't be removed.")
    else:
        pk = removal.plan.pk
        undo = f"{RESTORE}-{pk}" if removal.whole_plan else f"{UNDO_EDIT}-dated:{pk}"
        messages.success(
            request, f"Removed {removal.title} from the planner", extra_tags=f"action-{undo}"
        )
    return _back_to_planner(request, meal)


@require_POST
@login_required
def restore_plan(request, pk):
    """The Undo for a removed last meal: put its plan back on the calendar."""
    plan = get_object_or_404(MealPlan, pk=pk, household=get_household(request))
    try:
        placement.restore_plan(
            plan, request.POST.get("revision", ""), Actor(request.user, ChangeSource.MANUAL)
        )
    except StaleRevision:
        messages.error(request, "Plan changed, reload.")
    except EditError as exc:
        messages.error(request, str(exc))
    except PlanValidationError:
        messages.error(request, "Can't undo: this meal no longer works with your household.")
    else:
        messages.success(request, "Undone.")
    planner = f"{reverse('planning:planner')}?{urlencode({'date': plan.start_date.isoformat()})}"
    return redirect(_next_url(request, planner))
