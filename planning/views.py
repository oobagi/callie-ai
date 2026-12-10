"""Planner pages: Today and Calendar (#35), the Saved plans list and the saved plan page (#59),
the Shopping List (#38), plus placeholder routes for pages still to come.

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
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.vary import vary_on_headers
from django.views.generic import TemplateView

from accounts.scoping import StaleRevision, get_for_household_or_404, get_household
from catalog.models import Category
from planning.forms import AddItemForm, AmountForm
from planning.models import (
    ChangeSource,
    Meal,
    MealAllocation,
    MealPlan,
    MealSlot,
    PlanState,
    PlanTemplate,
    ShoppingItem,
)
from planning.nutrition_views import today_rows
from planning.prep_page import equipment_tiles
from planning.services import library
from planning.services.batches import PlanView, compute_batches
from planning.services.buy_units import buy_amount, buy_quantity
from planning.services.edits import Actor, EditError, NothingToUndo, undo
from planning.services.nutrition import recipe_nutrition
from planning.services.prep import compute_prep
from planning.services.quantities import COUNT, format_quantity, split_quantity
from planning.services.shopping import (
    ShoppingError,
    add_custom_item,
    clear_bought,
    grocery_estimate,
    household_shopping,
    remove_custom_item,
    set_item_checked,
    set_user_amount,
)
from planning.services.warnings import DIET, EQUIPMENT, FRIDGE_LIFE, plan_warnings
from planning.views_place import PLACED, PLACED_VIEW, clash_partners, warning_popup
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.callie import sync_callie_weeks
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


class PlanDetailView(PlaceholderView):
    """A dated plan's page (#37). Another household's plan is a 404."""

    extra_context = {"page_title": "Plan", "nav_section": "planner"}

    def get(self, request, *args, **kwargs):
        get_for_household_or_404(MealPlan, get_household(request), pk=kwargs["pk"])
        return super().get(request, *args, **kwargs)


FILTERS = [
    (library.ALL, "All", "layout-grid"),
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
ROTATION_ADDED = "rotation"  # "Added to your rotation · Dec 14–20 · View · Undo" (#45)
ROTATION_UNDO = "rotationundo"  # "Added for Dec 14–20 · Undo" on the Rotation page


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
    undo_url: str = ""


def _toasts(request):
    """Messages as toasts; an "action-<kind>-<id>" tag adds that button."""
    toasts = []
    for message in messages.get_messages(request):
        action = url = undo_url = ""
        for tag in message.extra_tags.split():
            if not tag.startswith("action-"):
                continue
            _prefix, kind, pk = tag.split("-", 2)
            if kind == UNDO_ARCHIVE:
                action, url = "Undo", reverse("planning:plan_unarchive", args=[pk])
            elif kind == OPEN_PLAN:
                action, url = "Open", reverse("planning:plan", args=[pk])
            elif kind == ROTATION_UNDO:
                action, url = "Undo", reverse("rotation:remove", args=[pk])
            elif kind == ROTATION_ADDED:
                action, url = "View", reverse("rotation:rotation")
                undo_url = reverse("rotation:remove", args=[pk])
            elif kind in (PLACED, PLACED_VIEW):  # calendar placement (#60)
                action, url = "View", reverse("planning:dated_plan", args=[pk])
                if kind == PLACED:
                    undo_url = reverse("planning:unplace", args=[pk])
        toasts.append(Toast(str(message), message.level_tag, action, url, undo_url))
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
    ChangeSource.CALLIE: ("Callie", "sparkles"),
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
        who, icon = _SOURCES.get(change.source, ("", "user"))
        if change.source == ChangeSource.CONNECTED_AGENT and change.agent:
            who = f"{change.agent} (connected agent)"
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
        equipment=equipment_tiles(batches, household),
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
    macros: object = None  # Macro Mini on the Up next card (#68)
    # Keep both left two plans in this slot: the first-placed plan's meals and the rest (#60).
    clash_existing: list = field(default_factory=list)
    clash_new: list = field(default_factory=list)

    @property
    def first_warning(self):
        """What a calendar chip's popup explains: nothing for a clash, else the first warning."""
        return None if self.clash or not self.warnings else self.warnings[0]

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
        by_id = {meal.pk: meal for meal in meals}
        for plan in plans:
            for warning in plan_warnings(plan):
                if warning.target_id in by_id:
                    warnings[warning.target_id].append(
                        warning_popup(
                            warning, WARNING_LABELS.get(warning.kind), by_id[warning.target_id]
                        )
                    )
            for day, prep in compute_prep(PlanView.of(plan)).items():
                if not monday <= day <= sunday + datetime.timedelta(days=7):
                    continue
                cook = cook_days.setdefault(day, CookDay(day))
                cook.minutes += prep.active_min
                cook.steps += [_step_text(item) for item in prep.tasks]

        # A clash is two plans in one slot (Keep both). Two snacks from one plan are fine.
        partners = clash_partners(meals)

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
                    clash=meal.pk in partners,
                    clash_existing=partners.get(meal.pk, ([], []))[0],
                    clash_new=partners.get(meal.pk, ([], []))[1],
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
            place_url=self.place_url(selected),
            add_meal_url=self.place_url(selected, tab="recipe"),
            prep_url=f"{reverse('planning:prep')}?{urlencode({'date': selected.isoformat()})}",
            callie_context=self.callie_context(selected, monday, plans, meals),
        )
        context.update(self.summary(household, today, plans, cook_days))
        if selected == today and not context["cook_today"]:
            context["up_next"] = _up_next(selected_day, household)
            if context["up_next"]:
                context["up_next"].up_next = True
                context["up_next"].macros = recipe_nutrition(context["up_next"].meal.recipe_version)
        if selected == today and selected_day.meals:
            context["today_nutrition"] = today_rows(household, today)
        if context["day_is_empty"]:
            context["next_up"] = _next_up(household, selected)
        return context

    def place_url(self, date, **extra):
        """Calendar placement (#60) from this day, coming back here."""
        params = {"date": date.isoformat(), **extra, "next": self.request.get_full_path()}
        return f"{reverse('planning:place')}?{urlencode(params)}"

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
        rotation = Rotation.objects.filter(household=household).first()
        if rotation is not None:
            sync_callie_weeks(rotation, today)  # a failed or ended draft shows right away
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
            context["rotation_week_lower"] = context["rotation_week"].lower()
            context["rotation_reason"] = run.reason.rstrip(".")
            waiting = run.result == RunResult.DRAFT_WAITING and run.generation_run_id
            context["rotation_url"] = (
                reverse("rotation:review", args=[run.pk])
                if waiting
                else reverse("rotation:rotation")
            )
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


# ---------- Shopping (docs/shopping.md) ----------

DAY = datetime.timedelta(days=1)
WEEK = datetime.timedelta(days=7)


def _week_word(monday: datetime.date, today: datetime.date) -> str:
    """The Planner's week names: "This week", "Next week", "Last week", else the dates."""
    gap = (monday - week_start(today)).days // 7
    words = {0: "This week", -1: "Last week", 1: "Next week"}
    return words.get(gap, _range_label(monday, monday + 6 * DAY))


def default_shopping_week(household, today: datetime.date) -> datetime.date:
    """The Monday of the next cook day's week, or this week's with no cook day ahead."""
    rows = (
        MealPlan.objects.filter(household=household)
        .exclude(state=PlanState.REMOVED)
        .values_list("cook_dates", flat=True)
    )
    ahead = [date for cook_dates in rows for date in cook_dates if date >= today]
    return week_start(min(ahead) if ahead else today)


# The list's sections, in store order (Penpot's Shopping board). Catalog categories fold into
# them; a category not named here, and anything new, shops in the Pantry.
SECTIONS = {
    "produce": "Produce",
    "protein": "Protein",
    "dairy": "Dairy",
    "bakery": "Bakery",
    "frozen": "Frozen",
    "pantry": "Pantry",
}
_SECTION_OF = {
    Category.PRODUCE: "produce",
    Category.MEAT_SEAFOOD: "protein",
    Category.DAIRY_EGGS: "dairy",
    Category.BAKERY: "bakery",
    Category.FROZEN: "frozen",
}


def _section(category: str) -> str:
    return _SECTION_OF.get(category, "pantry")


@dataclass(frozen=True)
class Row:
    """One row on the page: a merged line or one household item."""

    ids: tuple[int, ...]
    name: str
    amount: str
    checked: bool
    custom: bool
    edit_url: str

    @property
    def dom_id(self) -> str:
        return f"shop-{'item' if self.custom else 'line'}-{self.ids[0]}"


def _edit_url(ids, week: str) -> str:
    query = [("item", pk) for pk in ids]
    if week:
        query.append(("week", week))
    return f"{reverse('planning:shopping_edit')}?{urlencode(query)}"


def _custom_amount(item: ShoppingItem) -> str:
    """A household item is one of it until someone types an amount."""
    if item.user_amount is None:
        return "1"
    return format_quantity(item.user_amount, item.unit_dimension)


def _line_amount(line, units: str) -> str:
    """What to buy: a typed amount exactly as typed, else the computed one in shopping words."""
    if line.user_amount is not None:
        return line.format(units)
    return buy_amount(
        line.amount,
        line.unit_dimension,
        units,
        slug=line.ingredient.slug,
        category=line.category,
    )


def _groups(to_buy: dict[str, list[Row]], prefix: str) -> list[dict]:
    """Store sections in order, each with an id unique on the page."""
    order = list(SECTIONS)
    return [
        {"key": f"{prefix}-{key}", "label": SECTIONS[key], "rows": rows}
        for key, rows in sorted(to_buy.items(), key=lambda pair: order.index(pair[0]))
    ]


def shopping_context(household, week: str = "") -> dict:
    """Everything the page and its htmx updates show for one calendar week.

    Weeks are the Planner's (Monday to Sunday). Each cook date in the week with shopping gets
    its own section, so checks and edits stay on that date's lines. Cook dates before today are
    left out. Household items show once, on the default week (the next cook day's).
    """
    today = household_today(household)
    default = default_shopping_week(household, today)
    picked = _parse_date(week)
    monday = week_start(picked) if picked else default
    sunday = monday + 6 * DAY
    week = monday.isoformat()
    with_custom = monday == default
    shopping = household_shopping(household, max(monday, today), sunday, with_custom=with_custom)
    units = household.units

    by_date: dict[datetime.date, list] = defaultdict(list)
    for _category, lines in shopping.groups:
        for line in lines:
            by_date[line.cook_date].append(line)

    days, left = [], 0
    for date in sorted(by_date):
        to_buy: dict[str, list[Row]] = {}
        bought: list[Row] = []
        for line in by_date[date]:
            row = Row(
                ids=tuple(line.item_ids),
                name=line.ingredient.name,
                amount=_line_amount(line, units),
                checked=line.checked,
                custom=False,
                edit_url=_edit_url(line.item_ids, week),
            )
            (bought if row.checked else to_buy.setdefault(_section(line.category), [])).append(row)
        groups = _groups(to_buy, date.isoformat())
        left += sum(len(group["rows"]) for group in groups)
        days.append(
            {
                "key": date.isoformat(),
                "weekday": f"{date:%A}",
                "date": f"{date:%b} {date.day}",
                "groups": groups,
                "bought": bought,
            }
        )

    custom: list[Row] = []
    custom_bought: list[Row] = []
    for item in shopping.custom:
        row = Row(
            ids=(item.pk,),
            name=item.name,
            amount=_custom_amount(item),
            checked=item.checked,
            custom=True,
            edit_url=_edit_url([item.pk], week),
        )
        (custom_bought if row.checked else custom).append(row)
    left += len(custom)

    word = _week_word(monday, today)
    range_label = _range_label(monday, sunday)
    nav = reverse("planning:shopping")
    return {
        "nav_section": "shopping",
        "week": week,
        "week_word": word,
        "week_label": range_label,
        "subtitle": range_label if word == range_label else f"{word} · {range_label}",
        "prev_week_url": f"{nav}?{urlencode({'week': (monday - WEEK).isoformat()})}",
        "next_week_url": f"{nav}?{urlencode({'week': (monday + WEEK).isoformat()})}",
        "days": days,
        "custom": custom,
        "custom_bought": custom_bought,
        "can_clear": bool(custom_bought),
        "left": left,
        "empty": not days and not custom and not custom_bought,
        "add_hint": _add_hint(_week_word(default, today), default == week_start(today)),
        "display_units": units,
    }


def _add_hint(default_word: str, this_week: bool) -> str:
    """Household items stay on the default week's list until checked."""
    if this_week:
        return "It stays on this week's list until you check it."
    if default_word.endswith("week"):
        return f"It stays on {default_word.lower()}'s list until you check it."
    return f"It stays on the list for {default_word} until you check it."


def _week_url(week: str) -> str:
    url = reverse("planning:shopping")
    return f"{url}?{urlencode({'week': week})}" if week else url


def _week(value) -> str:
    """A submitted week (any day in it), as its Monday; anything else means the default week."""
    date = _parse_date(value)
    return week_start(date).isoformat() if date else ""


def _picked_week(data) -> str:
    """`week`, or `day` from links made before weeks (a cook day's date)."""
    return _week(data.get("week")) or _week(data.get("day"))


def _item_ids(values) -> list[int]:
    try:
        ids = [int(value) for value in values]
    except TypeError, ValueError:
        raise Http404 from None
    if not ids:
        raise Http404
    return ids


def _left_text(left: int) -> str:
    if left == 0:
        return "Nothing left to buy."
    return f"{left} left to buy." if left != 1 else "1 left to buy."


def _respond(request, household, week: str, status: str = "", add_form=None, removed=None):
    """The updated list for htmx, or back to the page without JavaScript.

    `removed` is a household item just removed; its toast offers Undo.
    """
    if not request.htmx:
        return redirect(_week_url(week))
    context = shopping_context(household, week)
    context["add_form"] = add_form or AddItemForm()
    context["removed"] = removed
    context["status"] = f"{status} {_left_text(context['left'])}".strip()
    return render(request, "planning/shopping/update.html", context)


class ShoppingView(LoginRequiredMixin, TemplateView):
    template_name = "planning/shopping/page.html"

    def get_context_data(self, **kwargs):
        household = get_household(self.request)
        context = super().get_context_data(**kwargs)
        context.update(shopping_context(household, _picked_week(self.request.GET)))
        context["add_form"] = AddItemForm()
        return context


def _names(household, ids) -> str:
    rows = ShoppingItem.objects.filter(household=household, pk__in=ids).select_related("ingredient")
    return next((row.ingredient.name if row.ingredient else row.name for row in rows), "Item")


@login_required
@require_POST
def shopping_check(request):
    household = get_household(request)
    ids = _item_ids(request.POST.getlist("item"))
    checked = request.POST.get("checked") == "true"
    try:
        set_item_checked(household, ids, checked)
    except ShoppingItem.DoesNotExist:
        raise Http404 from None
    name = _names(household, ids)
    status = f"{name} checked." if checked else f"{name} unchecked."
    return _respond(request, household, _picked_week(request.POST), status)


@login_required
@require_POST
def shopping_add(request):
    household = get_household(request)
    week = _picked_week(request.POST)
    form = AddItemForm(request.POST)
    # The Remove toast's Undo sends the item's amount and check too.
    restore = request.POST.get("restore") == "1"
    if form.is_valid():
        try:
            item = add_custom_item(
                household,
                form.cleaned_data["name"],
                (request.POST.get("amount") or None) if restore else None,
                checked=restore and request.POST.get("checked") == "true",
            )
        except ShoppingError as error:
            form.add_error("name", str(error))
        else:
            done = f"{item.name} is back." if restore else f"{item.name} added."
            if not request.htmx:
                messages.success(request, done)
            return _saved(request, household, week, done)
    if not request.htmx:
        for error in form.errors.get("name", []):
            messages.error(request, error)
        return redirect(_week_url(week))
    if request.POST.get("sheet"):
        # The phone sheet shows its own error; the list behind it stays as it was.
        context = {
            "add_form": form,
            "sheet": True,
            "week": week,
            "add_hint": shopping_context(household, week)["add_hint"],
        }
        response = render(request, "planning/shopping/add_form.html", context)
        response["HX-Retarget"] = "#shopping-add-body"
        response["HX-Reswap"] = "innerHTML"
        return response
    return _respond(request, household, week, "", add_form=form)


@login_required
@require_POST
def shopping_remove(request):
    """Remove one of the household's own items from the edit sheet, with Undo."""
    household = get_household(request)
    week = _picked_week(request.POST)
    ids = _item_ids(request.POST.getlist("item"))
    if len(ids) != 1:
        raise Http404
    try:
        item = remove_custom_item(household, ids[0])
    except ShoppingItem.DoesNotExist:
        raise Http404 from None
    status = f"{item.name} removed."
    if not request.htmx:
        messages.success(request, status)
        return redirect(_week_url(week))
    return _saved(request, household, week, status, removed=item)


@login_required
@require_POST
def shopping_clear(request):
    household = get_household(request)
    cleared = clear_bought(household)
    status = f"Cleared {cleared} bought item{'s' if cleared != 1 else ''}."
    return _saved(request, household, _picked_week(request.POST), status)


@dataclass(frozen=True)
class EditTarget:
    """The merged line or household item the Edit amount form changes."""

    ids: tuple[int, ...]
    name: str
    dimension: str
    custom: bool
    quantity: Decimal | None
    planned: Decimal | None
    edited: bool


def _edit_target(household, ids) -> EditTarget:
    rows = list(
        ShoppingItem.objects.filter(household=household, pk__in=set(ids))
        .select_related("ingredient")
        .order_by("id")
    )
    if not rows or len(rows) != len(set(ids)):
        raise Http404
    first = rows[0]
    custom = first.plan_id is None
    if custom and len(rows) > 1:
        raise Http404
    if any(
        (row.ingredient_id, row.unit_dimension) != (first.ingredient_id, first.unit_dimension)
        for row in rows
    ):
        raise Http404
    edited = any(row.user_amount is not None for row in rows)
    if custom:
        return EditTarget((first.pk,), first.name, COUNT, True, first.user_amount, None, edited)
    planned = sum((row.amount for row in rows), Decimal(0))
    quantity = sum(
        (row.user_amount if row.user_amount is not None else row.amount for row in rows),
        Decimal(0),
    )
    return EditTarget(
        tuple(row.pk for row in rows),
        first.ingredient.name,
        first.unit_dimension,
        False,
        quantity,
        planned,
        edited,
    )


def _amount_form(target: EditTarget, units: str, data=None) -> AmountForm:
    """Starts from the amount the row shows: a typed amount as typed, else the rounded one."""
    if target.edited:
        shown = target.quantity
    elif target.custom:
        shown = Decimal(1)
    else:
        shown = buy_quantity(target.quantity, target.dimension, units)
    number, unit = split_quantity(shown, target.dimension, units)
    initial = {"amount": number, "unit": unit}
    return AmountForm(data, initial=initial, dimension=target.dimension, units=units)


def _edit_context(household, target: EditTarget, form, week: str) -> dict:
    planned = ""
    if target.planned is not None:
        planned = format_quantity(target.planned, target.dimension, household.units)
    return {
        "nav_section": "shopping",
        "target": target,
        "form": form,
        "has_unit": "unit" in form.fields,
        "planned": planned,
        "week": week,
        "back_url": _week_url(week),
    }


@login_required
@require_GET
def shopping_edit(request):
    """Edit amount: the dialog body for htmx, or a page of its own without JavaScript."""
    household = get_household(request)
    target = _edit_target(household, _item_ids(request.GET.getlist("item")))
    week = _picked_week(request.GET)
    context = _edit_context(household, target, _amount_form(target, household.units), week)
    template = "planning/shopping/edit_form.html" if request.htmx else "planning/shopping/edit.html"
    return render(request, template, context)


@login_required
@require_POST
def shopping_amount(request):
    household = get_household(request)
    target = _edit_target(household, _item_ids(request.POST.getlist("item")))
    week = _picked_week(request.POST)

    if request.POST.get("reset"):
        set_user_amount(household, target.ids, None)
        return _saved(request, household, week, f"{target.name} reset.")

    form = _amount_form(target, household.units, request.POST)
    if form.is_valid():
        try:
            set_user_amount(household, target.ids, form.stored_amount())
        except ShoppingError as error:
            form.add_error("amount", str(error))
        else:
            return _saved(request, household, week, f"{target.name} amount saved.")

    context = _edit_context(household, target, form, week)
    if request.htmx:
        response = render(request, "planning/shopping/edit_form.html", context)
        response["HX-Retarget"] = "#shopping-edit-body"
        response["HX-Reswap"] = "innerHTML"
        return response
    return render(request, "planning/shopping/edit.html", context, status=400)


def _saved(request, household, week: str, status: str, removed=None):
    response = _respond(request, household, week, status, removed=removed)
    if request.htmx:
        response["HX-Trigger"] = "shoppingSaved"
    return response
