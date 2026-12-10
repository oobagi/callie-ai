"""Scenario 8, Prep: checks on a cook day survive logout; a meal past fridge life is frozen with a
thaw step the day before; one that can't be frozen warns with "Add a cook day" (docs/prep.md)."""

import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import (
    Household,
    create_account,
    generate_plan,
    log_in,
    log_out,
    next_monday,
    place_plan,
)

ONE_COOK_DAY = Household(cook_days=["Sun"])


def open_prep(page):
    page.goto("/prep/")
    return page.get_by_role("main")


@waits_on(163, 164, 161)
def test_checks_survive_logout_and_thaw_steps(site):
    page = site.new_page()
    account = create_account(page, ONE_COOK_DAY)
    plan = generate_plan(site, page)
    place_plan(page, plan, next_monday())

    main = open_prep(page)
    boxes = main.get_by_role("checkbox").filter(has_not=page.locator("[disabled]"))
    expect(boxes.first).to_be_visible()
    first, second = boxes.nth(0), boxes.nth(1)
    first.check()
    second.check()
    expect(first).to_be_checked()

    log_out(page)
    log_in(page, account)
    main = open_prep(page)
    boxes = main.get_by_role("checkbox").filter(has_not=page.locator("[disabled]"))
    expect(boxes.nth(0)).to_be_checked()
    expect(boxes.nth(1)).to_be_checked()

    # One cook day for a 7-day plan: late meals go to the freezer and thaw the day before.
    page.goto(plan)
    page.get_by_role("main").locator("label").filter(
        has_text=re.compile(r"^\s*Prep\s*$")
    ).first.click()
    expect(page.get_by_text(re.compile(r"\bThaw\b", re.I)).first).to_be_visible()
    expect(page.get_by_text(re.compile(r"\bFreeze\b", re.I)).first).to_be_visible()


@pytest.mark.local_only
@waits_on(163, 164, 161)
def test_cant_freeze_warns_add_a_cook_day(site):
    """Locally, move a can't-freeze meal past its fridge life and look for the fix. Hosted, see
    the manual step in docs/acceptance.md."""
    import datetime

    from planning.models import Meal

    page = site.new_page()
    create_account(page, ONE_COOK_DAY)
    plan = generate_plan(site, page)
    place_plan(page, plan, next_monday())
    meal = (
        Meal.objects.filter(recipe_version__storage_rule__freezer_days__isnull=True)
        .order_by("date")
        .first()
    )
    if meal is None:
        pytest.skip("the generated plan has no meal that can't be frozen")
    meal.date = meal.date + datetime.timedelta(days=10)
    meal.save(update_fields=["date"])
    page.goto(f"/plans/dated/{meal.plan_id}/")
    expect(
        page.get_by_role("button", name=re.compile(r"Add a cook day", re.I)).first
    ).to_be_visible()
