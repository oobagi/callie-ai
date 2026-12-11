"""Scenario 7, Shopping: lines combine and group by category; overlapping plans share one rice
line; the week picker moves by calendar week and each cook date is its own section; edit, add,
check; checks and edits survive a plan edit and a new login, and the other cook day keeps its own
(docs/shopping.md).

Locally the plan is the `sample_plan` fixture: cook days Day 1 and Day 6, rice only on Day 1."""

import re

import pytest
from playwright.sync_api import expect

from .flows import (
    RICE_BOX,
    RICE_LINE,
    assert_replaced,
    day_meals,
    log_in,
    log_out,
    next_sunday,
    open_shopping,
    place_plan,
    place_recipe,
    plan_account,
    recipe_pk,
)


def rice(scope):
    return scope.get_by_role("checkbox", name=RICE_BOX)


def rice_amount(scope):
    return scope.get_by_role("link", name=RICE_LINE)


def cook_date(page, day):
    """One cook date's section of the week's list. A week can hold several cook dates, each with
    its own rice line, so per-date checks look inside the date's section."""
    return page.get_by_role("main").get_by_role(
        "region", name=f"{day:%A}, {day:%b} {day.day}", exact=True
    )


def edit_amount(page, link, amount: str):
    link.click()
    page.get_by_label("Amount", exact=True).fill(amount)
    page.get_by_role("button", name="Save", exact=True).last.click()
    expect(link).to_have_attribute("aria-label", re.compile(rf", {amount} g$"))


def add_item(page, name):
    page.get_by_role("textbox", name="Add an item").first.fill(name)
    page.get_by_role("button", name="Add item").first.click()
    expect(page.get_by_role("checkbox", name=name)).to_be_visible()


@pytest.mark.costly
def test_overlapping_plans_one_rice_line_grouped_by_category(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)
    place_plan(page, plan, sunday, choice="Keep both")  # two plans, both need rice

    main = open_shopping(page, sunday)
    expect(rice(page)).to_have_count(1)
    if not site.hosted:
        expect(rice_amount(page)).to_have_attribute("aria-label", re.compile(r", 660 g$"))

    # The Sunday cook date is its own section, grouped by category: each category once.
    day = main.get_by_role("region", name=re.compile(r"^Sunday"))
    headings = day.get_by_role("heading", level=3).all_inner_texts()
    assert len(headings) >= 2 and len(headings) == len(set(headings)), headings
    produce = day.get_by_role("region", name="Produce")
    expect(produce.get_by_role("checkbox", name="Broccoli")).to_be_visible()
    expect(produce.get_by_role("checkbox", name=RICE_BOX)).to_have_count(0)

    # The Planner's week picker: Day 6 (Friday) is in the next calendar week.
    weeks = main.get_by_role("navigation", name="Choose week")
    label = weeks.locator(".date-nav__label").inner_text()
    weeks.get_by_role("link", name="Next week").click()
    expect(page).to_have_url(re.compile(r"week=\d{4}-\d{2}-\d{2}"))
    main = page.get_by_role("main")
    expect(main.locator(".date-nav__label")).not_to_have_text(label)
    if not site.hosted:  # the live model picks its own cook days
        expect(main.get_by_role("region", name=re.compile(r"^Friday"))).to_be_visible()
        expect(rice(page)).to_have_count(0)  # the Day 6 batch is chili, no rice


@pytest.mark.costly
def test_checks_and_edits_survive_a_plan_edit_and_a_new_login(site):
    page = site.new_page()
    account, plan = plan_account(site, page)
    week1, week2 = next_sunday(1), next_sunday(2)
    place_plan(page, plan, week1)
    place_plan(page, plan, week2)

    open_shopping(page, week1)
    edit_amount(page, rice_amount(cook_date(page, week1)), "500")
    rice(cook_date(page, week1)).click()
    expect(rice(cook_date(page, week1))).to_be_checked()
    add_item(page, "Paper towels")

    # The other Sunday's rice keeps its own amount and stays unchecked.
    open_shopping(page, week2)
    expect(rice(cook_date(page, week2))).to_have_count(1)
    expect(rice(cook_date(page, week2))).not_to_be_checked()
    if not site.hosted:
        expect(rice_amount(cook_date(page, week2))).to_have_attribute(
            "aria-label", re.compile(r", 330 g$")
        )

    # Edit the plan: Sunday dinner becomes soup. Rice is still needed for the tofu bowl, so the
    # line stays, with its check and edited amount.
    before = day_meals(page, week1)
    place_recipe(page, recipe_pk(page, "Red lentil soup"), week1, choice="Replace")
    assert_replaced(before, day_meals(page, week1), "Red lentil soup")
    if not site.hosted:
        from planning.models import ShoppingItem

        [line] = ShoppingItem.objects.filter(cook_date=week1, ingredient__slug="sample-white-rice")
        assert line.amount < 330, line.amount  # recalculated for the tofu bowl alone
        assert (line.user_amount, line.checked) == (500, True)
    open_shopping(page, week1)
    expect(rice(cook_date(page, week1))).to_be_checked()
    expect(rice_amount(cook_date(page, week1))).to_have_attribute(
        "aria-label", re.compile(r", 500 g$")
    )

    log_out(page)
    log_in(page, account)
    open_shopping(page, week1)
    expect(rice(cook_date(page, week1))).to_be_checked()
    expect(rice_amount(cook_date(page, week1))).to_have_attribute(
        "aria-label", re.compile(r", 500 g$")
    )
    expect(page.get_by_role("checkbox", name="Paper towels")).to_be_visible()
    open_shopping(page, week2)
    expect(rice(cook_date(page, week2))).not_to_be_checked()


@pytest.mark.costly
def test_added_item_check_persists_and_clears(site):
    page = site.new_page()
    account, plan = plan_account(site, page)
    place_plan(page, plan, next_sunday())
    open_shopping(page)
    add_item(page, "Paper towels")
    towels = page.get_by_role("checkbox", name="Paper towels")
    towels.click()
    expect(towels).to_be_checked()

    log_out(page)
    log_in(page, account)
    open_shopping(page)
    bought = page.get_by_role("region", name="Bought")
    expect(bought.get_by_role("checkbox", name="Paper towels")).to_be_checked()

    page.get_by_role("button", name="Clear bought").click()
    # It asks first (#shopping-clear).
    page.get_by_role("dialog", name="Clear bought items?").get_by_role(
        "button", name="Clear bought"
    ).click()
    expect(page.get_by_role("checkbox", name="Paper towels")).to_have_count(0)
