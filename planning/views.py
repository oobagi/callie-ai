"""Planner pages: Today and Calendar (#35), plus placeholder routes for pages still to come.

Today (`/planner/`) and Calendar (`/planner/calendar/`) share one template: the week grid (the
phone's week strip), the selected day's meals, and the Callie Summary. Every date is the
household's own (its time zone). Rendering only reads: nothing here saves, so a reload changes
nothing.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Prefetch
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.generic import TemplateView

from accounts.scoping import get_for_household_or_404, get_household
from planning.models import Meal, MealAllocation, MealPlan, MealSlot, PlanState
from planning.services.batches import PlanView
from planning.services.prep import compute_prep
from planning.services.shopping import household_shopping
from planning.services.warnings import DIET, EQUIPMENT, FRIDGE_LIFE, plan_warnings
from rotation.models import RotationRun, RunResult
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


class SavedPlansView(PlaceholderView):
    """Saved plans (#59)."""

    extra_context = {"page_title": "Saved plans", "nav_section": "planner"}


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
                url=reverse("planning:plan", args=[plan.pk]),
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
                "url": reverse("planning:plan", args=[plan.pk]),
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
