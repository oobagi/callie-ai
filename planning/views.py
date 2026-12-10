import datetime
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from accounts.scoping import get_household
from catalog.models import Category
from planning.forms import AddItemForm, AmountForm
from planning.models import MealPlan, PlanState, ShoppingItem
from planning.services.buy_units import buy_amount, buy_quantity
from planning.services.quantities import COUNT, format_quantity, split_quantity
from planning.services.shopping import (
    ShoppingError,
    add_custom_item,
    clear_bought,
    household_shopping,
    set_item_checked,
    set_user_amount,
)


class PlaceholderView(LoginRequiredMixin, TemplateView):
    """Stand-in for a page that isn't built yet. Replace the view body; keep the route name."""

    template_name = "pages/placeholder.html"


class PlannerView(PlaceholderView):
    extra_context = {"page_title": "Planner", "nav_section": "planner"}


class NutritionView(PlaceholderView):
    extra_context = {"page_title": "Nutrition", "nav_section": "nutrition"}


# ---------- Shopping (docs/shopping.md) ----------

DAY = datetime.timedelta(days=1)
WEEK = 7
NO_COOK_DAY_SPAN = 7  # with no cook day ahead, the list covers the next 7 days


def household_today(household) -> datetime.date:
    """Today in the household's timezone."""
    try:
        zone = ZoneInfo(household.timezone)
    except ZoneInfoNotFoundError, ValueError:
        zone = datetime.UTC
    return timezone.now().astimezone(zone).date()


@dataclass(frozen=True)
class CookDayTab:
    """One cook-day tab: batches cooked from `start` through `end` (the cook day)."""

    label: str
    start: datetime.date
    end: datetime.date

    @property
    def key(self) -> str:
        return self.end.isoformat()


def cook_day_tabs(household, today: datetime.date) -> list[CookDayTab]:
    """The next cook days of the household's dated plans, as tabs.

    "This week" and "Next week" for a household that cooks once a week; day names ("Wednesday",
    "Sunday", "Next Wednesday") for one that cooks more often, up to three. Empty with no cook
    day ahead.
    """
    rows = (
        MealPlan.objects.filter(household=household)
        .exclude(state=PlanState.REMOVED)
        .values_list("cook_dates", flat=True)
    )
    dates = sorted({date for cook_dates in rows for date in cook_dates if date >= today})
    several = len(household.cook_days or []) > 1 or any(
        (later - earlier).days < WEEK for earlier, later in pairwise(dates[:3])
    )
    dates = dates[: 3 if several else 2]

    tabs, start = [], today
    for index, date in enumerate(dates):
        if several:
            label = date.strftime("%A")
            if (date - today).days >= WEEK:
                label = f"Next {label}"
        else:
            label = ("This week", "Next week")[index]
        tabs.append(CookDayTab(label, start, date))
        start = date + DAY
    return tabs


def _short_date(date: datetime.date) -> str:
    return f"{date:%a}, {date:%b} {date.day}"


def _span(start: datetime.date, end: datetime.date) -> str:
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day}–{end:%b} {end.day}"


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


def _edit_url(ids, day: str) -> str:
    query = [("item", pk) for pk in ids]
    if day:
        query.append(("day", day))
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


def shopping_context(household, day: str = "") -> dict:
    """Everything the page and its htmx updates show for one cook-day tab."""
    today = household_today(household)
    tabs = cook_day_tabs(household, today)
    selected = next((tab for tab in tabs if tab.key == day), tabs[0] if tabs else None)

    if selected is None:
        start, end = today, today + (NO_COOK_DAY_SPAN - 1) * DAY
        subtitle, day = f"Next 7 days · {_span(start, end)}", ""
    else:
        start, end = selected.start, selected.end
        subtitle, day = f"Buy by {_short_date(end)}", selected.key
    # Household items show on the default tab (the next cook day) only.
    with_custom = selected is None or selected is tabs[0]
    shopping = household_shopping(household, start, end, with_custom=with_custom)
    units = household.units

    to_buy: dict[str, list[Row]] = {}
    bought: list[Row] = []
    for category, lines in shopping.groups:
        for line in lines:
            row = Row(
                ids=tuple(line.item_ids),
                name=line.ingredient.name,
                amount=_line_amount(line, units),
                checked=line.checked,
                custom=False,
                edit_url=_edit_url(line.item_ids, day),
            )
            (bought if row.checked else to_buy.setdefault(_section(category), [])).append(row)
    for item in shopping.custom:
        row = Row(
            ids=(item.pk,),
            name=item.name,
            amount=_custom_amount(item),
            checked=item.checked,
            custom=True,
            edit_url=_edit_url([item.pk], day),
        )
        (bought if row.checked else to_buy.setdefault(_section(item.category), [])).append(row)

    order = list(SECTIONS)
    groups = [
        {"key": key, "label": SECTIONS[key], "rows": rows}
        for key, rows in sorted(to_buy.items(), key=lambda pair: order.index(pair[0]))
    ]
    left = sum(len(group["rows"]) for group in groups)
    return {
        "nav_section": "shopping",
        "tabs": [
            {"label": tab.label, "url": _tab_url(tab.key), "selected": tab is selected}
            for tab in tabs
        ],
        "subtitle": subtitle,
        "day": day,
        "groups": groups,
        "bought": bought,
        "can_clear": with_custom and any(row.custom for row in bought),
        "left": left,
        "empty": not groups and not bought,
        "add_hint": _add_hint(tabs[0].label if tabs else ""),
        "display_units": units,
    }


def _add_hint(first_tab: str) -> str:
    """Household items stay on the default (first) tab until checked."""
    if not first_tab:
        return "It stays on your list until you check it."
    owner = first_tab[0].lower() + first_tab[1:] if first_tab.startswith("This") else first_tab
    return f"It stays on {owner}'s list until you check it."


def _tab_url(day: str) -> str:
    url = reverse("planning:shopping")
    return f"{url}?{urlencode({'day': day})}" if day else url


def _day(value: str) -> str:
    """A submitted tab key, if it is a date; anything else means the default tab."""
    try:
        return datetime.date.fromisoformat(value).isoformat()
    except TypeError, ValueError:
        return ""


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


def _respond(request, household, day: str, status: str = "", add_form=None):
    """The updated list for htmx, or back to the page without JavaScript."""
    if not request.htmx:
        return redirect(_tab_url(day))
    context = shopping_context(household, day)
    context["add_form"] = add_form or AddItemForm()
    context["status"] = f"{status} {_left_text(context['left'])}".strip()
    return render(request, "planning/shopping/update.html", context)


class ShoppingView(LoginRequiredMixin, TemplateView):
    template_name = "planning/shopping/page.html"

    def get_context_data(self, **kwargs):
        household = get_household(self.request)
        context = super().get_context_data(**kwargs)
        context.update(shopping_context(household, _day(self.request.GET.get("day"))))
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
    return _respond(request, household, _day(request.POST.get("day")), status)


@login_required
@require_POST
def shopping_add(request):
    household = get_household(request)
    day = _day(request.POST.get("day"))
    form = AddItemForm(request.POST)
    if form.is_valid():
        try:
            item = add_custom_item(household, form.cleaned_data["name"])
        except ShoppingError as error:
            form.add_error("name", str(error))
        else:
            if not request.htmx:
                messages.success(request, f"Added {item.name}.")
            return _saved(request, household, day, f"{item.name} added.")
    if not request.htmx:
        for error in form.errors.get("name", []):
            messages.error(request, error)
        return redirect(_tab_url(day))
    if request.POST.get("sheet"):
        # The phone sheet shows its own error; the list behind it stays as it was.
        context = {
            "add_form": form,
            "sheet": True,
            "day": day,
            "add_hint": shopping_context(household, day)["add_hint"],
        }
        response = render(request, "planning/shopping/add_form.html", context)
        response["HX-Retarget"] = "#shopping-add-body"
        response["HX-Reswap"] = "innerHTML"
        return response
    return _respond(request, household, day, "", add_form=form)


@login_required
@require_POST
def shopping_clear(request):
    household = get_household(request)
    cleared = clear_bought(household)
    status = f"Cleared {cleared} bought item{'s' if cleared != 1 else ''}."
    return _respond(request, household, _day(request.POST.get("day")), status)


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


def _edit_context(household, target: EditTarget, form, day: str) -> dict:
    planned = ""
    if target.planned is not None:
        planned = format_quantity(target.planned, target.dimension, household.units)
    return {
        "nav_section": "shopping",
        "target": target,
        "form": form,
        "has_unit": "unit" in form.fields,
        "planned": planned,
        "day": day,
        "back_url": _tab_url(day),
    }


@login_required
@require_GET
def shopping_edit(request):
    """Edit amount: the dialog body for htmx, or a page of its own without JavaScript."""
    household = get_household(request)
    target = _edit_target(household, _item_ids(request.GET.getlist("item")))
    day = _day(request.GET.get("day"))
    context = _edit_context(household, target, _amount_form(target, household.units), day)
    template = "planning/shopping/edit_form.html" if request.htmx else "planning/shopping/edit.html"
    return render(request, template, context)


@login_required
@require_POST
def shopping_amount(request):
    household = get_household(request)
    target = _edit_target(household, _item_ids(request.POST.getlist("item")))
    day = _day(request.POST.get("day"))

    if request.POST.get("reset"):
        set_user_amount(household, target.ids, None)
        return _saved(request, household, day, f"{target.name} reset.")

    form = _amount_form(target, household.units, request.POST)
    if form.is_valid():
        try:
            set_user_amount(household, target.ids, form.stored_amount())
        except ShoppingError as error:
            form.add_error("amount", str(error))
        else:
            return _saved(request, household, day, f"{target.name} amount saved.")

    context = _edit_context(household, target, form, day)
    if request.htmx:
        response = render(request, "planning/shopping/edit_form.html", context)
        response["HX-Retarget"] = "#shopping-edit-body"
        response["HX-Reswap"] = "innerHTML"
        return response
    return render(request, "planning/shopping/edit.html", context, status=400)


def _saved(request, household, day: str, status: str):
    response = _respond(request, household, day, status)
    if request.htmx:
        response["HX-Trigger"] = "shoppingSaved"
    return response
