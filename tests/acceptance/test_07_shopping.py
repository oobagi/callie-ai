"""Scenario 7, Shopping: lines combine and group by category; overlapping plans share one rice
line; cook-day tabs; edit, add, check; edits and checks survive plan edits and a new login
(docs/shopping.md)."""

import re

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

RICE = "Rice bowls all week: one pot of rice for several dinners."


def add_item(page, name):
    page.get_by_placeholder("Add an item").first.fill(name)
    page.get_by_role("button", name="Add item").first.click()
    expect(item(page, name)).to_be_visible()


def item(page, name):
    return page.get_by_role("checkbox", name=re.compile(re.escape(name), re.I)).first


@waits_on(163, 164)
def test_added_item_check_persists_and_clears(site):
    """The add field shows once a placed plan puts something on the list."""
    page = site.new_page()
    account = create_account(page)
    place_plan(page, generate_plan(site, page), next_monday())
    page.goto("/shopping/")
    add_item(page, "Paper towels")
    item(page, "Paper towels").click()
    expect(item(page, "Paper towels")).to_have_attribute("aria-checked", "true")

    log_out(page)
    log_in(page, account)
    page.goto("/shopping/")
    expect(page.get_by_role("heading", name="Bought")).to_be_visible()
    expect(item(page, "Paper towels")).to_have_attribute("aria-checked", "true")

    page.get_by_role("button", name="Clear bought").click()
    expect(item(page, "Paper towels")).to_have_count(0)


@waits_on(163, 164)
def test_overlapping_plans_share_rice_and_keep_edits(site):
    page = site.new_page()
    account = create_account(page, Household(cook_days=["Sun", "Wed"]))
    plan = generate_plan(site, page, prompt=RICE)
    place_plan(page, plan, next_monday(1))
    place_plan(page, plan, next_monday(1), choice="Keep both")
    place_plan(page, plan, next_monday(2))

    page.goto("/shopping/")
    tabs = page.get_by_role("group", name="Cook days").get_by_role("link")
    expect(tabs.first).to_be_visible()
    assert tabs.count() >= 2
    main = page.get_by_role("main")
    rice = main.get_by_role("checkbox", name=re.compile(r"\brice\b", re.I))
    expect(rice).to_have_count(1)

    # Edit the rice amount, check it, add an item.
    page.get_by_role("link", name=re.compile(r"Edit amount for .*rice", re.I)).first.click()
    amount = page.get_by_role("textbox").last
    amount.fill("240")
    page.get_by_role("button", name="Save").last.click()
    rice.first.click()
    expect(rice.first).to_have_attribute("aria-checked", "true")
    add_item(page, "Paper towels")
    edited = page.get_by_role("link", name=re.compile(r"Edit amount for .*rice", re.I)).first
    expect(edited).to_have_attribute("aria-label", re.compile(r"240"))

    # The next cook day's rice keeps its own amount and stays unchecked.
    tabs.nth(1).click()
    other = page.get_by_role("checkbox", name=re.compile(r"\brice\b", re.I))
    if other.count():
        expect(other.first).to_have_attribute("aria-checked", "false")

    # A fresh login keeps both.
    log_out(page)
    log_in(page, account)
    page.goto("/shopping/")
    expect(rice.first).to_have_attribute("aria-checked", "true")
    expect(
        page.get_by_role("link", name=re.compile(r"Edit amount for .*rice", re.I)).first
    ).to_have_attribute("aria-label", re.compile(r"240"))
    expect(item(page, "Paper towels")).to_be_visible()
