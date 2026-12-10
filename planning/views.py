"""Planner pages: Today and Calendar (#35), the Saved plans list and the saved plan page (#59),
plus placeholder routes for pages still to come.

Today (`/planner/`) and Calendar (`/planner/calendar/`) share one template: the week grid (the
phone's week strip), the selected day's meals, and the Callie Summary. Every date is the
household's own (its time zone). Rendering only reads: nothing here saves, so a reload changes
nothing.

Saved plans read and write through planning/services/library.py and the plan services; the views
hold no plan logic.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.staticfiles import finders
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers
from django.views.generic import TemplateView

from accounts.scoping import StaleRevision, get_for_household_or_404, get_household
from catalog.models import Category, OwnedEquipment
from planning.models import (
    ChangeSource,
    Meal,
    MealAllocation,
    MealPlan,
    MealSlot,
    PlanState,
    PlanTemplate,
)
from planning.services import library
from planning.services.batches import PlanView, compute_batches
from planning.services.edits import Actor, EditError, NothingToUndo, undo
from planning.services.prep import compute_prep
from planning.services.shopping import grocery_estimate, household_shopping
from planning.services.warnings import DIET, EQUIPMENT, FRIDGE_LIFE, plan_warnings
from rotation.models import RotationEntry, RotationRun, RunResult
from rotation.services.weeks import household_today, week_start

SLOT_RANK = {slot: rank for rank, slot in enumerate(MealSlot.values)}
# When a slot is over for the day, in household-local hours. Up next is the first meal whose slot
# hasn't ended.
SLOT_ENDS = {MealSlot.BREAKFAST: 11, MealSlot.LUNCH: 15, MealSlot.DINNER: 21, MealSlot.SNACK: 24}
WARNING_LABELS = {DIET: "Diet", FRIDGE_LIFE: "Fridge life", EQUIPMENT: "Equipment"}
STEPS_SHOWN = 3


class PlaceholderView(LoginRequiredMixin, TemplateView):
    """Stand-in for a page that isn't built yet. Replace the view body; keep the route name."""

    template_name = "pages/placeholder.html"


class ShoppingView(PlaceholderView):
    extra_context = {"page_title": "Shopping", "nav_section": "shopping"}


class NutritionView(PlaceholderView):
    extra_context = {"page_title": "Nutrition", "nav_section": "nutrition"}


class GenerateView(PlaceholderView):
    """New plan (#36)."""

    extra_context = {"page_title": "New plan", "nav_section": "planner"}


class PlaceView(PlaceholderView):
    """Calendar placement (#60). The Planner's Place buttons link here."""

    extra_context = {"page_title": "Place a plan", "nav_section": "planner"}


class PrepView(PlaceholderView):
    """Prep (#39). Cook-day links pass `?date=`."""

    extra_context = {"page_title": "Prep", "nav_section": "planner"}


class PlanDetailView(PlaceholderView):
    """A dated plan's page (#37). Another household's plan is a 404."""

    extra_context = {"page_title": "Plan", "nav_section": "planner"}

    def get(self, request, *args, **kwargs):
        get_for_household_or_404(MealPlan, get_household(request), pk=kwargs["pk"])
        return super().get(request, *args, **kwargs)


class NewPlanView(PlaceholderView):
    """New plan (#36 builds it)."""

    extra_context = {"page_title": "New plan", "nav_section": "planner"}


class PlacePlanView(PlaceholderView):
    """Place a saved plan on the calendar (#60 builds it)."""

    extra_context = {"page_title": "Place plan", "nav_section": "planner"}


FILTERS = [
    (library.ALL, "All", "grid"),
    (library.FAVORITES, "Favorites", "heart"),
    (library.IN_PLANNER, "In planner", "calendar-check"),
    (library.DRAFTS, "Drafts", "pencil"),
    (library.ARCHIVED, "Archived", "archive"),
]

SLOT_ORDER = {slot: index for index, slot in enumerate(MealSlot.values)}
HISTORY_SHOWN = 3

# Toast actions ride on a message's extra tags: "action-<kind>-<plan id>".
UNDO_ARCHIVE = "unarchive"
OPEN_PLAN = "open"


def _page(title, **context):
    return {"nav_section": "planner", "page_title": title, **context}


def _actor(request):
    return Actor(request.user, ChangeSource.MANUAL)


def _template_or_404(household, pk):
    rows = PlanTemplate.objects.filter(is_hidden=False)
    return get_for_household_or_404(rows, household, pk=pk)


@dataclass(frozen=True)
class Toast:
    text: str
    tone: str
    action: str = ""
    url: str = ""


def _toasts(request):
    """Messages as toasts; an "action-<kind>-<id>" tag adds that button."""
    toasts = []
    for message in messages.get_messages(request):
        action = url = ""
        for tag in message.extra_tags.split():
            if not tag.startswith("action-"):
                continue
            _prefix, kind, pk = tag.split("-", 2)
            if kind == UNDO_ARCHIVE:
                action, url = "Undo", reverse("planning:plan_unarchive", args=[pk])
            elif kind == OPEN_PLAN:
                action, url = "Open", reverse("planning:plan", args=[pk])
        toasts.append(Toast(str(message), message.level_tag, action, url))
    return toasts


@vary_on_headers("HX-Request", "HX-Target")
@login_required
def saved_plans(request):
    household = get_household(request)
    filters = library.Filters.from_mapping(request.GET)
    cards = library.saved_plans(household, filters)
    # The first visit to an empty library shows "No saved plans yet" in place of the toolbar.
    empty_library = (
        not cards
        and not filters.query
        and not PlanTemplate.objects.filter(household=household, is_hidden=False).exists()
    )
    context = _page(
        "Saved plans",
        cards=cards,
        query=filters.query,
        view=filters.view,
        filters=FILTERS,
        empty_library=empty_library,
        # Everything is archived: the All view points there instead of back to itself.
        all_archived=not cards
        and not empty_library
        and not filters.query
        and filters.view == library.ALL,
        toasts=_toasts(request),
    )
    if request.htmx and request.htmx.target == "plan-results":
        return render(request, "plans/_results.html", context)
    return render(request, "plans/list.html", context)


# ---------- Plan page ----------


@dataclass(frozen=True)
class MealRow:
    meal: object  # ViewMeal
    eaters_note: str

    @property
    def version(self):
        return self.meal.recipe_version

    @property
    def slot_label(self):
        return MealSlot(self.meal.slot).label


@dataclass(frozen=True)
class PlanDay:
    number: int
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
class GroceryGroup:
    label: str
    lines: list


@dataclass(frozen=True)
class HistoryRow:
    who: str
    text: str
    when: str
    icon: str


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


def _days(template, view, members):
    by_day = defaultdict(list)
    for meal in view.meals:
        by_day[meal.day].append(meal)
    return [
        PlanDay(
            number=day + 1,
            meals=[
                MealRow(meal, _eaters_note(meal, members))
                for meal in sorted(
                    by_day.get(day, ()),
                    key=lambda meal: (SLOT_ORDER.get(meal.slot, 9), meal.slot_index),
                )
            ],
        )
        for day in range(template.days)
    ]


def _cook_days(prep, template):
    one = len(template.cook_days) <= 1
    return [
        GlanceCookDay(
            label="Cook day" if one else f"Day {day + 1} cook",
            minutes=prep[day].active_min + prep[day].hands_off_min if day in prep else 0,
        )
        for day in sorted(template.cook_days)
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


def _groceries(template):
    labels = dict(Category.choices)
    groups = defaultdict(list)
    for line in grocery_estimate(template):
        groups[line.category].append(line)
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
    ChangeSource.CALLIE: ("Callie", "stars"),
    ChangeSource.CONNECTED_AGENT: ("Connected agent", "plug"),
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


def _history(template, household, user, today):
    rows = []
    for change in template.changes.select_related("actor"):
        who, icon = _SOURCES.get(change.source, ("", "person"))
        if not who:
            who = _person(change.actor, household, user)
        summary = change.summary[:1].lower() + change.summary[1:]
        rows.append(HistoryRow(who, summary, _when(change.created_at, household, today), icon))
    return rows


@login_required
def plan_detail(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    view = PlanView.from_template(template)
    members = list(household.members.order_by("position", "pk"))
    batches, _errors = compute_batches(view)
    prep = compute_prep(view)
    today = household_today(household)
    history = _history(template, household, request.user, today)
    context = _page(
        template.name or "Plan",
        template=template,
        in_rotation=RotationEntry.objects.filter(template=template).exists(),
        breaks_restrictions=any(w.kind == DIET for w in plan_warnings(template)),
        confirm_archive=request.GET.get("confirm") == "archive",
        days=_days(template, view, members),
        people=len({eater.pk for meal in view.meals for eater in meal.eaters}),
        cook_days=_cook_days(prep, template),
        equipment=_equipment(batches, household),
        prep_days=[(day + 1, prep[day]) for day in sorted(prep)],
        groceries=_groceries(template),
        history=history[:HISTORY_SHOWN],
        all_history=history,
        can_undo=bool(history),
        toasts=_toasts(request),
    )
    return render(request, "plans/detail.html", context)


# ---------- Actions ----------


def _back(request, pk):
    """The page to return to: the list when the action came from it, else the plan."""
    target = request.POST.get("next", "")
    if target == "list":
        return redirect("planning:saved_plans")
    return redirect("planning:plan", pk=pk)


def _run(request, action):
    """Run a library action; a stale or refused one shows its message as an error toast."""
    try:
        return action()
    except PlanTemplate.DoesNotExist:
        raise Http404 from None
    except (EditError, StaleRevision) as error:
        messages.error(request, str(error) or "Plan changed, reload.")
        return None


@require_POST
@login_required
def plan_favorite(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    favorite = request.POST.get("favorite") == "1"
    _run(request, lambda: library.set_template_favorite(template, favorite, _actor(request)))
    if request.htmx:
        template.refresh_from_db()
        return render(
            request,
            "plans/_favorite.html",
            {"template": template, "next": request.POST.get("next", "")},
        )
    return _back(request, pk)


@require_POST
@login_required
def plan_duplicate(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    copy = _run(request, lambda: library.duplicate_template(template, _actor(request)))
    if copy is not None:
        messages.success(request, "Copy made", extra_tags=f"action-{OPEN_PLAN}-{copy.pk}")
    return _back(request, pk)


@require_POST
@login_required
def plan_archive(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    confirmed = request.POST.get("remove_from_rotation") == "1"
    in_rotation = RotationEntry.objects.filter(template=template).exists()
    try:
        library.archive_template(template, _actor(request), remove_from_rotation=confirmed)
    except library.InRotation:
        # The page asks first; without script the form lands here, so ask on the plan page.
        return redirect(f"{reverse('planning:plan', args=[pk])}?confirm=archive")
    except EditError as error:
        messages.error(request, str(error))
        return _back(request, pk)
    # Unarchive doesn't bring rotation rows back, so a plan that left the rotation gets no Undo.
    undo_tag = "" if in_rotation else f"action-{UNDO_ARCHIVE}-{template.pk}"
    messages.success(request, f"Archived {template.name}", extra_tags=undo_tag)
    return redirect("planning:saved_plans")


@require_POST
@login_required
def plan_unarchive(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    _run(request, lambda: library.unarchive_template(template, _actor(request)))
    if request.POST.get("next") == "plan":
        return redirect("planning:plan", pk=pk)
    return redirect("planning:saved_plans")


@require_POST
@login_required
def plan_rename(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    name = request.POST.get("name", "")
    if _run(request, lambda: library.rename_template(template, name, _actor(request))):
        messages.success(request, "Name saved.")
    return redirect("planning:plan", pk=pk)


@require_POST
@login_required
def plan_undo(request, pk):
    household = get_household(request)
    template = _template_or_404(household, pk)
    try:
        undo(template, request.POST.get("revision", ""), _actor(request))
    except NothingToUndo:
        messages.info(request, "Nothing to undo.")
    except StaleRevision:
        messages.error(request, "Plan changed, reload.")
    except EditError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Undone.")
    return redirect("planning:plan", pk=pk)


# ---------- Planner ----------


def _parse_date(value):
    """An ISO date from the query string, or None. Years at the edge of the calendar are
    dropped so the week math and the prev and next links can't overflow."""
    try:
        date = datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None
    if date and not datetime.MINYEAR < date.year < datetime.MAXYEAR:
        return None
    return date


def _duration(minutes: int) -> str:
    """'45 min', '1h', '1h 50m'."""
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours}h {rest}m" if rest else f"{hours}h"


def _range_label(start: datetime.date, end: datetime.date) -> str:
    """'Nov 16–22', or 'Nov 30–Dec 6' across months."""
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


def _day_label(day: datetime.date) -> str:
    return f"{day:%a, %b} {day.day}"


def _relative_word(day: datetime.date, today: datetime.date) -> str:
    gap = (day - today).days
    return {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(gap, f"{day:%A}")


def _eaters_label(eaters, members) -> str:
    """Who's eating, only when it isn't everyone: 'Just you', 'Ava only', 'You and Ava'."""
    if not eaters or {m.pk for m in eaters} >= {m.pk for m in members}:
        return ""
    names = ["you" if m.is_owner else m.name for m in eaters]
    if len(names) == 1:
        return "Just you" if names[0] == "you" else f"{names[0]} only"
    names.sort(key=lambda name: name != "you")
    text = ", ".join(names[:-1]) + f" and {names[-1]}"
    return text[0].upper() + text[1:]


@dataclass
class MealItem:
    meal: Meal
    title: str
    slot_label: str
    eaters: str = ""
    warnings: list = field(default_factory=list)
    batch_date: datetime.date | None = None
    clash: bool = False
    up_next: bool = False

    @property
    def batch_note(self) -> str:
        """'From Sunday's batch' for leftovers; empty when cooked the same day."""
        if self.batch_date is None or self.batch_date >= self.meal.date:
            return ""
        return f"From {self.batch_date:%A}'s batch"


@dataclass
class CookDay:
    date: datetime.date
    minutes: int = 0
    steps: list = field(default_factory=list)

    @property
    def duration(self) -> str:
        return _duration(self.minutes)

    @property
    def shown_steps(self):
        return self.steps[:STEPS_SHOWN]

    @property
    def more_steps(self) -> int:
        return max(len(self.steps) - STEPS_SHOWN, 0)


@dataclass
class Day:
    date: datetime.date
    url: str
    is_today: bool
    is_selected: bool
    is_past: bool
    meals: list = field(default_factory=list)
    cook: CookDay | None = None


@dataclass
class PlanBar:
    """A plan's bar in the week row. Columns are 1-based (Monday is 1)."""

    plan: MealPlan
    url: str
    column: int
    span: int
    from_last_week: bool
    into_next_week: bool
    range_label: str
    overlaps: list = field(default_factory=list)


def _plan_bars(plans, monday, sunday):
    """One row: plans side by side; a plan that overlaps a placed one becomes a '+1' chip."""
    placed: list[PlanBar] = []
    extra: list[MealPlan] = []
    for plan in sorted(plans, key=lambda p: (p.start_date, p.pk)):
        first, last = max(plan.start_date, monday), min(plan.end_date, sunday)
        if any(
            not (last < bar_first(bar, monday) or first > bar_last(bar, monday)) for bar in placed
        ):
            extra.append(plan)
            continue
        placed.append(
            PlanBar(
                plan=plan,
                url=reverse("planning:dated_plan", args=[plan.pk]),
                column=(first - monday).days + 1,
                span=(last - first).days + 1,
                from_last_week=plan.start_date < monday,
                into_next_week=plan.end_date > sunday,
                range_label=_range_label(plan.start_date, plan.end_date),
            )
        )
    for plan in extra:
        # The chip sits where the later plan starts, on the bar that covers that day.
        start = max(plan.start_date, monday)
        host = next(b for b in placed if bar_first(b, monday) <= start <= bar_last(b, monday))
        host.overlaps.append(
            {
                "plan": plan,
                "url": reverse("planning:dated_plan", args=[plan.pk]),
                "offset": (start - bar_first(host, monday)).days,
                "range_label": _range_label(plan.start_date, plan.end_date),
            }
        )
    return placed


def bar_first(bar: PlanBar, monday):
    return monday + datetime.timedelta(days=bar.column - 1)


def bar_last(bar: PlanBar, monday):
    return monday + datetime.timedelta(days=bar.column + bar.span - 2)


class PlannerView(LoginRequiredMixin, TemplateView):
    """Today: the selected day (default today) in its week. `?date=YYYY-MM-DD` picks a day."""

    template_name = "planning/planner.html"
    mode = "today"

    def selected_date(self, today):
        return _parse_date(self.request.GET.get("date")) or today

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        household = get_household(self.request)
        today = household_today(household)
        selected = self.selected_date(today)
        monday = week_start(selected)
        sunday = monday + datetime.timedelta(days=6)
        week = [monday + datetime.timedelta(days=i) for i in range(7)]
        members = list(household.members.all())

        plans = [
            plan
            for plan in MealPlan.objects.filter(
                household=household,
                start_date__lte=sunday,
                start_date__gte=monday - datetime.timedelta(days=6),
            ).exclude(state=PlanState.REMOVED)
            if plan.end_date >= monday
        ]
        meals = list(
            Meal.objects.filter(plan__in=plans, date__gte=monday, date__lte=sunday)
            .select_related("recipe_version__recipe", "plan")
            .prefetch_related(
                "eaters",
                Prefetch(
                    "allocations",
                    queryset=MealAllocation.objects.select_related("batch"),
                ),
            )
        )
        meals.sort(key=lambda m: (m.date, SLOT_RANK.get(m.slot, 9), m.slot_index, m.pk))

        warnings = defaultdict(list)
        cook_days: dict[datetime.date, CookDay] = {}
        for plan in plans:
            for warning in plan_warnings(plan):
                if warning.target_id is not None:
                    warnings[warning.target_id].append(
                        {"label": WARNING_LABELS.get(warning.kind), "text": warning.message}
                    )
            for day, prep in compute_prep(PlanView.of(plan)).items():
                if not monday <= day <= sunday + datetime.timedelta(days=7):
                    continue
                cook = cook_days.setdefault(day, CookDay(day))
                cook.minutes += prep.active_min
                cook.steps += [_step_text(item) for item in prep.tasks]

        # A clash is two plans in one slot (Keep both). Two snacks from one plan are fine.
        slots = defaultdict(set)
        for meal in meals:
            slots[(meal.date, meal.slot)].add(meal.plan_id)

        days = []
        for date in week:
            day = Day(
                date=date,
                url=f"{reverse('planning:planner')}?{urlencode({'date': date.isoformat()})}",
                is_today=date == today,
                is_selected=date == selected,
                is_past=date < today,
            )
            day.meals = [
                MealItem(
                    meal=meal,
                    title=meal.recipe_version.title,
                    slot_label=meal.get_slot_display(),
                    eaters=_eaters_label(list(meal.eaters.all()), members),
                    warnings=warnings.get(meal.pk, []),
                    batch_date=_batch_date(meal),
                    clash=len(slots[(meal.date, meal.slot)]) > 1,
                )
                for meal in meals
                if meal.date == date
            ]
            plan_cook = any(date in plan.cook_dates for plan in plans)
            if plan_cook:
                day.cook = cook_days.get(date) or CookDay(date)
            days.append(day)

        selected_day = days[(selected - monday).days]
        context.update(
            nav_section="planner",
            page_title="Planner",
            mode=self.mode,
            today=today,
            selected=selected,
            selected_day=selected_day,
            selected_word=_relative_word(selected, today),
            selected_label=_day_label(selected),
            is_today=selected == today,
            days=days,
            week_label=_range_label(monday, sunday),
            week_word=self.week_word(monday, today),
            prev_week_url=self.week_url(monday - datetime.timedelta(days=7)),
            next_week_url=self.week_url(monday + datetime.timedelta(days=7)),
            prev_day_url=self.day_url(selected - datetime.timedelta(days=7)),
            next_day_url=self.day_url(selected + datetime.timedelta(days=7)),
            bars=_plan_bars(plans, monday, sunday),
            week_is_empty=not meals,
            day_is_empty=not selected_day.meals and selected_day.cook is None,
            place_url=f"{reverse('planning:place')}?{urlencode({'date': selected.isoformat()})}",
            prep_url=f"{reverse('planning:prep')}?{urlencode({'date': selected.isoformat()})}",
            callie_context=self.callie_context(selected, monday, plans, meals),
        )
        context.update(self.summary(household, today, plans, cook_days))
        if selected == today and not context["cook_today"]:
            context["up_next"] = _up_next(selected_day, household)
            if context["up_next"]:
                context["up_next"].up_next = True
        if context["day_is_empty"]:
            context["next_up"] = _next_up(household, selected)
        return context

    def week_word(self, monday, today):
        gap = (monday - week_start(today)).days // 7
        return {0: "This week", -1: "Last week", 1: "Next week"}.get(gap)

    def week_url(self, monday):
        return f"{reverse('planning:calendar')}?{urlencode({'week': monday.isoformat()})}"

    def day_url(self, date):
        return f"{reverse('planning:planner')}?{urlencode({'date': date.isoformat()})}"

    def summary(self, household, today, plans, cook_days):
        """The Callie Summary: today's cooking, what's left to buy, and a waiting rotation week.

        Built from plan data, with no AI call.
        """
        upcoming = sorted({d for plan in plans for d in plan.cook_dates if d > today})
        later = (
            MealPlan.objects.filter(household=household, start_date__gt=today)
            .exclude(state=PlanState.REMOVED)
            .values_list("cook_dates", flat=True)
        )
        upcoming = sorted(set(upcoming) | {d for dates in later for d in dates if d > today})
        cook_today = any(today in plan.cook_dates for plan in plans)
        context = {
            "cook_today": cook_days.get(today, CookDay(today)) if cook_today else None,
            "callie_mood": "cooking" if cook_today else "default",
            "next_cook": None,
            "shop_count": None,
            "rotation_run": None,
        }
        if upcoming:
            next_date = upcoming[0]
            next_cook = cook_days.get(next_date) or CookDay(next_date)
            if next_date not in cook_days:
                next_cook = _cook_day_for(household, next_date) or next_cook
            context["next_cook"] = next_cook
            context["next_cook_word"] = (
                f"{next_date:%A}" if (next_date - today).days < 7 else _day_label(next_date)
            )
            shopping = household_shopping(household, today, next_date, with_custom=False)
            context["shop_count"] = sum(1 for line in shopping.lines if not line.checked)
            context["shopping_url"] = reverse("planning:shopping")
            context["next_cook_url"] = self.day_url(next_date)
        this_week = week_start(today)
        run = (
            RotationRun.objects.filter(
                rotation__household=household,
                week_start__in=[this_week, this_week + datetime.timedelta(days=7)],
                result__in=[RunResult.DRAFT_WAITING, RunResult.FAILED],
            )
            .order_by("week_start")
            .first()
        )
        if run:
            context["rotation_run"] = run
            context["rotation_week"] = (
                "This week's" if run.week_start == this_week else ("Next week's")
            )
            context["rotation_url"] = reverse("rotation:rotation")
        return context

    def callie_context(self, selected, monday, plans, meals):
        """What Callie sees from this page (docs/ai.md#the-agent): IDs only, checked again
        against the household before a turn uses them."""
        return {
            "page": "planner",
            "view": self.mode,
            "date": selected.isoformat(),
            "week_start": monday.isoformat(),
            "plan_ids": [plan.pk for plan in plans],
            "meal_ids": [meal.pk for meal in meals if meal.date == selected],
        }


class CalendarView(PlannerView):
    """Calendar: one week, Mon to Sun. `?week=YYYY-MM-DD` picks the week (any day in it)."""

    mode = "calendar"

    def selected_date(self, today):
        picked = _parse_date(self.request.GET.get("week"))
        if picked is None or week_start(picked) == week_start(today):
            return today
        return week_start(picked)


def _up_next(day, household):
    """The first of today's meals whose slot hasn't ended, in household time."""
    hour = timezone.now().astimezone(ZoneInfo(household.timezone)).hour
    return next((item for item in day.meals if SLOT_ENDS.get(item.meal.slot, 24) > hour), None)


def _batch_date(meal):
    return min((a.batch.cook_date for a in meal.allocations.all()), default=None)


def _step_text(item) -> str:
    if item.step is not None:
        return item.step.text
    return f"Thaw {item.meal.recipe_version.title.lower()} in the fridge"


def _cook_day_for(household, date):
    """Prep totals for a cook day outside the shown week."""
    cook = CookDay(date)
    plans = MealPlan.objects.filter(household=household, cook_dates__contains=[date]).exclude(
        state=PlanState.REMOVED
    )
    for plan in plans:
        prep = compute_prep(PlanView.of(plan)).get(date)
        if prep:
            cook.minutes += prep.active_min
            cook.steps += [_step_text(item) for item in prep.tasks]
    return cook


def _next_up(household, after):
    """The first meal after `after`: '{slot} on {day}'."""
    meal = (
        Meal.objects.filter(plan__household=household, date__gt=after)
        .exclude(plan__state=PlanState.REMOVED)
        .order_by("date")
        .first()
    )
    if meal is None:
        return None
    first = min(
        Meal.objects.filter(plan__household=household, date=meal.date).exclude(
            plan__state=PlanState.REMOVED
        ),
        key=lambda m: (SLOT_RANK.get(m.slot, 9), m.slot_index),
    )
    return f"{first.get_slot_display().lower()} on {_day_label(first.date)}"
