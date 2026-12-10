"""Scenario 4, Math: one rice batch feeds two meals and raw rice is counted once; servings follow
eaters and portion sizes; US units change display only (docs/data.md)."""

import re

from playwright.sync_api import expect

from .conftest import waits_on
from .flows import Household, Person, create_account, generate_plan, plan_id

HOME = Household(people=[Person("Alex", "1"), Person("Ava", "0.75"), Person("Sam", "1.5")])
RICE = "Rice bowls all week: one pot of rice for several dinners."


def _tab(page, name):
    page.get_by_role("main").locator("label").filter(
        has_text=re.compile(rf"^\s*{name}\s*$")
    ).first.click()


def set_units(page, label):
    page.goto("/settings/household/")
    page.locator("label").filter(has_text=label).click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page).to_have_url(re.compile(r"/settings/$"))


@waits_on(163)
def test_shared_rice_and_servings(site):
    page = site.new_page()
    create_account(page, HOME)
    url = generate_plan(site, page, prompt=RICE)

    page.goto(url)
    main = page.get_by_role("main")
    # Everyone eats by default: 1 + ¾ + 1½ = 3¼ servings.
    expect(main.get_by_text(re.compile(r"3¼ servings")).first).to_be_visible()

    _tab(page, "Prep")
    rice_step = main.get_by_text(re.compile(r"rice", re.I)).first
    expect(rice_step).to_be_visible()
    expect(main.get_by_text(re.compile(r"Feeds [2-9] meals")).first).to_be_visible()

    _tab(page, "Groceries")
    lines = main.get_by_role("listitem").filter(has_text=re.compile(r"\brice\b", re.I))
    expect(lines).to_have_count(1)

    if not site.hosted:
        from planning.models import PlanTemplate

        template = PlanTemplate.objects.get(pk=plan_id(url))
        assert template.meals.count() >= 2


@waits_on(163, 130)
def test_us_units_change_display_only(site):
    page = site.new_page()
    create_account(page, HOME)
    url = generate_plan(site, page, prompt=RICE)
    page.goto(url)
    _tab(page, "Groceries")
    main = page.get_by_role("main")
    expect(main.get_by_text(re.compile(r"\d\s?(g|kg|ml|l)\b")).first).to_be_visible()
    before = None
    if not site.hosted:
        from planning.models import ShoppingItem

        before = list(ShoppingItem.objects.order_by("pk").values_list("pk", "amount"))

    set_units(page, "US (cups, oz, lb)")

    page.goto(url)
    _tab(page, "Groceries")
    expect(main.get_by_text(re.compile(r"\d\s?(oz|lb|cups?|tbsp|tsp)\b")).first).to_be_visible()
    if before is not None:
        from planning.models import ShoppingItem

        after = list(ShoppingItem.objects.order_by("pk").values_list("pk", "amount"))
        assert after == before  # storage stays metric
