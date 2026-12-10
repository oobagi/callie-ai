"""Shopping List page (#38) on the sample plan (#69)."""

import datetime
import re
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from accounts.models import Household
from catalog.models import Category
from planning.models import Meal, MealPlan, ShoppingItem
from planning.services.batches import rebuild_batches
from planning.services.shopping import (
    add_custom_item,
    household_shopping,
    rebuild_shopping,
    set_item_checked,
)
from planning.views import SECTIONS, _section
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
WEDNESDAY = SAMPLE_SUNDAY + 3 * DAY
SATURDAY = SAMPLE_SUNDAY - DAY
URL = reverse("planning:shopping")
HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def sp():
    return sample_plan()


@pytest.fixture
def today(monkeypatch):
    """Pin the household's today; defaults to the Saturday before the sample Sunday."""
    holder = {"date": SATURDAY}
    monkeypatch.setattr("planning.views.household_today", lambda household: holder["date"])
    return holder


@pytest.fixture
def client(sp, today):
    client = Client()
    client.force_login(sp.household.owner)
    return client


def rebuild(*plans):
    for plan in plans:
        rebuild_batches(plan)
        rebuild_shopping(plan)


def add_meal(plan, version, date, slot, eaters):
    meal = Meal.objects.create(plan=plan, recipe_version=version, date=date, slot=slot)
    meal.eaters.set(eaters)
    return meal


def tab(day):
    return f"{URL}?day={day.isoformat()}"


def text(response):
    return re.sub(r"\s+", " ", response.content.decode())


def rows(response):
    """{name: (amount, checked)} for every row on the page."""
    html = response.content.decode()
    found = {}
    for item in re.findall(r'<li class="shop-item.*?</li>', html, re.S):
        name = re.search(r'shop-item__name">(.*?)</span>', item, re.S).group(1)
        amount = re.search(r"shop-item__amount[^>]*>(.*?)</a>", item, re.S).group(1)
        checked = 'aria-checked="true"' in item
        assert name not in found, f"{name} shows twice"
        found[name] = (amount.strip(), checked)
    return found


def ids_for(response, name):
    html = response.content.decode()
    for item in re.findall(r'<li class="shop-item.*?</li>', html, re.S):
        if f'shop-item__name">{name}</span>' in item:
            return [int(pk) for pk in re.findall(r'name="item" value="(\d+)"', item)]
    raise AssertionError(f"no row for {name}")


def rice_on_three_days(sp):
    """Rice on Sunday from two plans, and on Wednesday from the sample plan alone."""
    jo, max_ = sp.members["jo"], sp.members["max"]
    bowl = sp.versions["chicken-rice-bowl"]
    sp.plan.cook_dates = [SAMPLE_SUNDAY, WEDNESDAY, SAMPLE_FRIDAY]
    sp.plan.save()
    add_meal(sp.plan, bowl, WEDNESDAY, "lunch", [jo, max_])
    other = MealPlan.objects.create(
        household=sp.household, start_date=SAMPLE_SUNDAY, days=1, cook_dates=[SAMPLE_SUNDAY]
    )
    add_meal(other, bowl, SAMPLE_SUNDAY, "lunch", [jo])
    rebuild(sp.plan, other)
    return other


# Access


def test_visitors_sign_in_first(sp, today):
    response = Client().get(URL)
    assert response.status_code == 302
    assert reverse("account_login") in response["Location"]


def test_posts_need_a_csrf_token(sp, today):
    rebuild(sp.plan)
    client = Client(enforce_csrf_checks=True)
    client.force_login(sp.household.owner)
    item = sp.plan.shopping_items.first()
    response = client.post(reverse("planning:shopping_check"), {"item": item.pk, "checked": "true"})
    assert response.status_code == 403
    item.refresh_from_db()
    assert not item.checked


def make_other_household():
    owner = get_user_model().objects.create_user("other", "other@example.com", "x-Pass-1234")
    household = Household.objects.create(owner=owner, cook_days=[6])
    return household, add_custom_item(household, "Coffee")


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("shopping_check", {"checked": "true"}),
        ("shopping_amount", {"amount": "3"}),
    ],
)
def test_another_households_items_are_404_and_unchanged(client, sp, name, data):
    rebuild(sp.plan)
    _household, coffee = make_other_household()
    mine = sp.plan.shopping_items.first()
    # Mixing in one of my own ids changes nothing either.
    response = client.post(reverse(f"planning:{name}"), {**data, "item": [mine.pk, coffee.pk]})
    assert response.status_code == 404
    coffee.refresh_from_db()
    mine.refresh_from_db()
    assert not coffee.checked and coffee.user_amount is None
    assert not mine.checked and mine.user_amount is None


def test_another_households_item_has_no_edit_form(client):
    _household, coffee = make_other_household()
    response = client.get(reverse("planning:shopping_edit"), {"item": coffee.pk})
    assert response.status_code == 404


@pytest.mark.parametrize("item", ["", "abc", "1.5"])
def test_bad_item_ids_are_404(client, item):
    response = client.post(reverse("planning:shopping_check"), {"item": item, "checked": "true"})
    assert response.status_code == 404


# Tabs and scope


def test_two_cook_days_a_week_get_day_names_and_the_next_is_selected(client, sp, today):
    rebuild(sp.plan)
    response = client.get(URL)
    page = text(response)
    tabs = re.findall(
        r'class="segmented__option" href="([^"]+)"( aria-current="page")?\s*><span>(\w[\w ]*)<',
        page,
    )
    assert [(label, bool(current)) for _url, current, label in tabs] == [
        ("Sunday", True),
        ("Friday", False),
    ]
    assert "Buy by Sun, Dec 13" in page
    assert "plan picker" not in page.lower()

    today["date"] = SAMPLE_SUNDAY - 4 * DAY  # Wednesday: Friday the 18th is next week
    page = text(client.get(URL))
    assert ">Sunday<" in page and ">Next Friday<" in page


def test_cooking_once_a_week_gets_this_week_and_next_week(client, sp, today):
    Household.objects.filter(pk=sp.household.pk).update(cook_days=[6])
    sp.plan.cook_dates = [SAMPLE_SUNDAY]
    sp.plan.save()
    later = MealPlan.objects.create(
        household=sp.household,
        start_date=SAMPLE_SUNDAY + 7 * DAY,
        days=1,
        cook_dates=[SAMPLE_SUNDAY + 7 * DAY],
    )
    add_meal(
        later,
        sp.versions["chicken-rice-bowl"],
        SAMPLE_SUNDAY + 7 * DAY,
        "lunch",
        [sp.members["jo"]],
    )
    rebuild(sp.plan, later)
    page = text(client.get(URL))
    assert ">This week<" in page and ">Next week<" in page
    assert "Buy by Sun, Dec 13" in page
    assert "Buy by Sun, Dec 20" in text(client.get(tab(SAMPLE_SUNDAY + 7 * DAY)))


def test_no_cook_day_ahead_shows_the_next_seven_days_without_tabs(client, sp, today):
    today["date"] = datetime.date(2026, 12, 28)
    add_custom_item(sp.household, "Paper towels")
    page = text(client.get(URL))
    assert "shop-tabs" not in page
    assert "Next 7 days · Dec 28–Jan 3" in page
    assert "Paper towels" in page


def test_nothing_to_buy(client, sp, today):
    today["date"] = datetime.date(2026, 12, 28)
    page = text(client.get(URL))
    assert "Nothing to buy yet" in page
    assert "Put a plan on the calendar and its groceries show up here." in page
    button = r'<a href="([^"]+)"[^>]*><span class="btn__label">([^<]+)</span>'
    links = dict(re.findall(button, page))
    assert links[reverse("planning:generate")] == "Plan a new week"
    assert links[reverse("planning:place")] == "Place a saved plan"
    assert "data-shop-add" not in page  # Penpot's Nothing to buy has no Add an item box
    assert "Buy by" not in page and "Next 7 days" not in page


def test_each_tab_shows_only_its_cook_day(client, sp):
    rebuild(sp.plan)
    sunday = rows(client.get(URL))
    friday = rows(client.get(tab(SAMPLE_FRIDAY)))
    assert "White rice" in sunday
    assert "White rice" not in friday
    expected = household_shopping(
        sp.household, SAMPLE_SUNDAY + DAY, SAMPLE_FRIDAY, with_custom=False
    )
    assert set(friday) == {line.ingredient.name for line in expected.lines}


def test_an_unknown_day_falls_back_to_the_next_cook_day(client, sp):
    rebuild(sp.plan)
    page = text(client.get(f"{URL}?day=not-a-date"))
    assert "Buy by Sun, Dec 13" in page


def test_categories_fold_into_store_sections_in_order(client, sp):
    rebuild(sp.plan)
    add_custom_item(sp.household, "Paper towels")
    page = text(client.get(URL))
    labels = re.findall(r'class="section-header__title" id="shop-group-[\w-]+">([^<]+)<', page)
    assert labels == sorted(labels, key=list(SECTIONS.values()).index)
    assert len(labels) == len(set(labels))
    assert set(labels) <= set(SECTIONS.values()) and "Pantry" in labels


@pytest.mark.parametrize(
    ("category", "section"),
    [
        (Category.PRODUCE, "produce"),
        (Category.MEAT_SEAFOOD, "protein"),
        (Category.DAIRY_EGGS, "dairy"),
        (Category.FROZEN, "frozen"),
        (Category.CONDIMENTS_SAUCES, "pantry"),
        (Category.SPICES_SEASONINGS, "pantry"),
        (Category.OTHER, "pantry"),
    ],
)
def test_each_catalog_category_has_a_section(category, section):
    assert _section(category) == section


# Scenario 7 and the cook-day example


def test_plans_sharing_an_ingredient_show_one_merged_line(client, sp):
    rice_on_three_days(sp)
    sunday = rows(client.get(URL))
    # 330 g from the sample plan and 66 g from the other plan, on one line, rounded up to 400 g.
    assert sunday["White rice"] == ("400 g", False)
    assert len(ids_for(client.get(URL), "White rice")) == 2


def test_sunday_rice_check_and_edit_leave_wednesday_alone_after_rebuild_and_sign_in(client, sp):
    other = rice_on_three_days(sp)
    ids = ids_for(client.get(URL), "White rice")
    day = SAMPLE_SUNDAY.isoformat()
    client.post(
        reverse("planning:shopping_amount"),
        {"item": ids, "amount": "300", "unit": "g", "day": day},
    )
    client.post(reverse("planning:shopping_check"), {"item": ids, "checked": "true", "day": day})

    def both_tabs():
        assert rows(client.get(URL))["White rice"] == ("300 g", True)
        assert rows(client.get(tab(WEDNESDAY)))["White rice"] == ("170 g", False)

    both_tabs()
    rebuild(sp.plan, other)
    client.logout()
    client.force_login(sp.household.owner)
    both_tabs()


def test_a_plan_edit_keeps_checks_on_surviving_lines(client, sp):
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    client.post(reverse("planning:shopping_check"), {"item": ids, "checked": "true"})
    sp.meals["rice_400"].delete()
    rebuild(sp.plan)
    assert rows(client.get(URL))["White rice"] == ("200 g", True)


def test_incompatible_units_stay_on_separate_lines(client, sp):
    rebuild(sp.plan)
    soy = sp.plan.shopping_items.get(cook_date=SAMPLE_SUNDAY, ingredient__slug="sample-soy-sauce")
    # The same ingredient also needed by weight, from another plan on the same day.
    other = MealPlan.objects.create(
        household=sp.household, start_date=SAMPLE_SUNDAY, days=1, cook_dates=[SAMPLE_SUNDAY]
    )
    ShoppingItem.objects.create(
        household=sp.household,
        plan=other,
        cook_date=SAMPLE_SUNDAY,
        ingredient=soy.ingredient,
        unit_dimension="mass",
        category=soy.category,
        amount=Decimal(50),
    )
    html = client.get(URL).content.decode()
    assert html.count('shop-item__name">Soy sauce</span>') == 2
    assert ">50 g</a>" in html


def test_amounts_use_the_households_display_units(client, sp):
    Household.objects.filter(pk=sp.household.pk).update(units="us")
    rebuild(sp.plan)
    assert rows(client.get(URL))["White rice"] == ("12 oz", False)


def test_no_pantry_or_prices(client, sp):
    rebuild(sp.plan)
    page = text(client.get(URL)).lower()
    # "Pantry" is only a store section (Penpot); nothing tracks what the household has on hand.
    assert "in your pantry" not in page and "on hand" not in page and "in stock" not in page
    assert "$" not in page and "price" not in page


# Check off


def test_check_without_javascript_redirects_back_to_the_tab(client, sp):
    rebuild(sp.plan)
    page = client.get(tab(SAMPLE_FRIDAY))
    ids = ids_for(page, next(iter(rows(page))))
    response = client.post(
        reverse("planning:shopping_check"),
        {"item": ids, "checked": "true", "day": SAMPLE_FRIDAY.isoformat()},
    )
    assert response.status_code == 302
    assert response["Location"] == tab(SAMPLE_FRIDAY)
    assert ShoppingItem.objects.get(pk=ids[0]).checked


def test_check_with_htmx_swaps_the_list_and_announces_the_total(client, sp):
    rebuild(sp.plan)
    page = client.get(URL)
    before = len(rows(page))
    ids = ids_for(page, "White rice")
    response = client.post(
        reverse("planning:shopping_check"),
        {"item": ids, "checked": "true", "day": SAMPLE_SUNDAY.isoformat()},
        **HTMX,
    )
    assert response.status_code == 200
    html = text(response)
    assert html.strip().startswith('<div id="shopping-list"')
    assert rows(response)["White rice"] == ("330 g", True)
    status = re.search(r'id="shopping-status" hx-swap-oob="innerHTML">([^<]*)<', html).group(1)
    assert status == f"White rice checked. {before - 1} left to buy."
    # Unchecking puts it back.
    response = client.post(
        reverse("planning:shopping_check"), {"item": ids, "checked": "false"}, **HTMX
    )
    assert rows(response)["White rice"] == ("330 g", False)


def test_checks_are_labelled_checkboxes_with_a_live_region(client, sp):
    rebuild(sp.plan)
    html = client.get(URL).content.decode()
    assert 'role="status" aria-live="polite"' in html
    for button in re.findall(
        r'<button type="submit" class="shop-item__check"[^>]*>.*?</button>', html, re.S
    ):
        assert 'role="checkbox"' in button and "aria-checked=" in button
        assert re.search(r'shop-item__name">\S', button)
    assert 'aria-label="Edit amount for White rice, 330 g"' in html


# Edit quantity


def test_edit_form_without_javascript(client, sp):
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    response = client.get(reverse("planning:shopping_edit"), {"item": ids})
    assert response.status_code == 200
    html = text(response)
    assert "<html" in html and "White rice" in html
    assert 'name="amount"' in html and 'value="330"' in html
    assert '<option value="g" selected>' in html

    response = client.post(
        reverse("planning:shopping_amount"), {"item": ids, "amount": "0", "unit": "g"}
    )
    assert response.status_code == 400
    assert "Enter an amount greater than zero." in text(response)

    response = client.post(
        reverse("planning:shopping_amount"), {"item": ids, "amount": "1.2", "unit": "kg"}
    )
    assert response.status_code == 302
    assert rows(client.get(URL))["White rice"] == ("1.2 kg", False)


def test_edit_in_us_units_is_stored_in_grams(client, sp):
    Household.objects.filter(pk=sp.household.pk).update(units="us")
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    client.post(reverse("planning:shopping_amount"), {"item": ids, "amount": "1", "unit": "lb"})
    item = ShoppingItem.objects.get(pk=ids[0])
    assert item.user_amount == Decimal("453.592")
    assert rows(client.get(URL))["White rice"] == ("1 lb", False)


def test_edit_with_htmx_closes_the_dialog_or_shows_the_error_in_it(client, sp):
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    response = client.get(reverse("planning:shopping_edit"), {"item": ids}, **HTMX)
    assert "<html" not in text(response)
    assert 'hx-target="#shopping-list"' in text(response)

    response = client.post(
        reverse("planning:shopping_amount"), {"item": ids, "amount": "abc", "unit": "g"}, **HTMX
    )
    assert response["HX-Retarget"] == "#shopping-edit-body"
    assert "Enter a number, like 2 or 1.5." in text(response)

    response = client.post(
        reverse("planning:shopping_amount"), {"item": ids, "amount": "250", "unit": "g"}, **HTMX
    )
    assert response["HX-Trigger"] == "shoppingSaved"
    assert rows(response)["White rice"] == ("250 g", False)


def test_edit_box_starts_from_the_amount_the_row_shows(client, sp):
    rebuild(sp.plan)
    page = client.get(URL)
    rounded = 0
    for name, (amount, _) in rows(page).items():
        match = re.fullmatch(r"([\d.]+) (g|kg|mL|L)", amount)
        if not match:
            continue
        form = text(client.get(reverse("planning:shopping_edit"), {"item": ids_for(page, name)}))
        assert f'value="{match[1]}"' in form, name
        assert f'<option value="{match[2]}" selected>' in form, name
        planned = re.search(r"Computed from your plans: ([^<]+)<", form)[1]
        rounded += planned != amount
    assert rounded, "no line rounds up, so this test checks nothing"


def test_edit_errors_are_marked_and_linked_to_the_field(client, sp):
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    response = client.post(
        reverse("planning:shopping_amount"), {"item": ids, "amount": "", "unit": "g"}, **HTMX
    )
    html = text(response)
    field = re.search(r'<input[^>]*name="amount"[^>]*>', html)[0]
    assert 'aria-invalid="true"' in field
    error_id = re.search(r'aria-describedby="([^" ]+)', field)[1]
    assert re.search(rf'id="{error_id}"[^>]*>Enter an amount.<', html)


def test_reset_returns_to_the_planned_amount(client, sp):
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    form = text(client.get(reverse("planning:shopping_edit"), {"item": ids}))
    assert "Reset to computed" in form
    client.post(reverse("planning:shopping_amount"), {"item": ids, "amount": "250", "unit": "g"})
    form = text(client.get(reverse("planning:shopping_edit"), {"item": ids}))
    assert "Reset to computed" in form
    client.post(reverse("planning:shopping_amount"), {"item": ids, "reset": "1"})
    assert rows(client.get(URL))["White rice"] == ("330 g", False)


def test_an_invalid_unit_is_an_error(client, sp):
    rebuild(sp.plan)
    ids = ids_for(client.get(URL), "White rice")
    response = client.post(
        reverse("planning:shopping_amount"), {"item": ids, "amount": "2", "unit": "cups"}
    )
    assert response.status_code == 400
    assert ShoppingItem.objects.get(pk=ids[0]).user_amount is None


# Add item and Clear bought


def test_added_items_show_on_the_default_tab_only(client, sp):
    rebuild(sp.plan)
    response = client.post(reverse("planning:shopping_add"), {"name": "Paper towels"})
    assert response.status_code == 302
    assert rows(client.get(URL))["Paper towels"] == ("1", False)
    assert "Paper towels" not in rows(client.get(tab(SAMPLE_FRIDAY)))


def test_add_with_htmx_and_a_blank_name(client, sp):
    rebuild(sp.plan)
    response = client.post(reverse("planning:shopping_add"), {"name": "  "}, **HTMX)
    assert response.status_code == 200
    assert "Enter an item name." in text(response)
    assert not ShoppingItem.objects.filter(plan__isnull=True).exists()

    response = client.post(reverse("planning:shopping_add"), {"name": "Foil"}, **HTMX)
    assert "Foil" in rows(response)
    assert "Foil added." in text(response)
    assert response["HX-Trigger"] == "shoppingSaved"


def test_the_add_sheet_shows_its_own_error(client, sp):
    rebuild(sp.plan)
    response = client.post(reverse("planning:shopping_add"), {"name": " ", "sheet": "1"}, **HTMX)
    assert response["HX-Retarget"] == "#shopping-add-body"
    html = text(response)
    assert "shop-add--sheet" in html and "shop-item" not in html
    field = re.search(r'<input[^>]*id="shopping-add-name"[^>]*>', html)[0]
    assert 'aria-invalid="true"' in field
    assert re.search(r'id="shopping-add-name_error"[^>]*>Enter an item name.<', html)
    assert not ShoppingItem.objects.filter(plan__isnull=True).exists()


def test_add_and_edit_forms_drop_a_second_submit(client, sp):
    rebuild(sp.plan)
    page = client.get(URL)
    edit = client.get(reverse("planning:shopping_edit"), {"item": ids_for(page, "White rice")})
    forms = [
        form
        for html in (text(page), text(edit))
        for form in re.findall(r'<form[^>]*hx-post="[^"]*/(?:add|amount)/"[^>]*>', html)
    ]
    assert len(forms) == 3  # inline add, the add sheet, Edit amount
    for form in forms:
        assert 'hx-sync="this:drop"' in form
        assert "hx-disabled-elt=" in form
    # Edit amount disables Save, not the Reset button that comes first in the form.
    edit_html = text(edit)
    assert 'hx-disabled-elt="find .shop-edit__save"' in edit_html
    save = re.search(r"<button[^>]*shop-edit__save[^>]*>", edit_html)
    assert save and 'type="submit"' in save.group(0)


def test_item_names_are_escaped(client, sp):
    client.post(reverse("planning:shopping_add"), {"name": '<img src=x onerror="alert(1)">'})
    html = client.get(URL).content.decode()
    assert "<img src=x" not in html
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html


def test_an_added_items_amount_is_a_plain_count(client, sp):
    item = add_custom_item(sp.household, "Paper towels")
    client.post(reverse("planning:shopping_amount"), {"item": item.pk, "amount": "2"})
    assert rows(client.get(URL))["Paper towels"] == ("2", False)


def test_clear_bought_removes_checked_added_items_and_keeps_plan_lines(client, sp):
    rebuild(sp.plan)
    towels = add_custom_item(sp.household, "Paper towels")
    foil = add_custom_item(sp.household, "Foil")
    rice = ids_for(client.get(URL), "White rice")
    set_item_checked(sp.household, [towels.pk], True)
    set_item_checked(sp.household, rice, True)

    page = text(client.get(URL))
    assert "Clear bought" in page
    bought = page.split('id="shop-group-bought"')[1]
    assert "Paper towels" in bought and "White rice" in bought

    response = client.post(reverse("planning:shopping_clear"), {}, **HTMX)
    assert "Cleared 1 bought item." in text(response)
    after = rows(response)
    assert "Paper towels" not in after
    assert after["White rice"] == ("330 g", True)
    assert after["Foil"] == ("1", False)
    assert not ShoppingItem.objects.filter(pk=towels.pk).exists()
    assert ShoppingItem.objects.filter(pk=foil.pk).exists()


def test_clear_bought_is_hidden_when_it_would_do_nothing(client, sp):
    rebuild(sp.plan)
    set_item_checked(sp.household, ids_for(client.get(URL), "White rice"), True)
    assert "Clear bought" not in text(client.get(URL))
