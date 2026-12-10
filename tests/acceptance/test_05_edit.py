"""Scenario 5, Edit: change a meal's eaters by hand; Callie edits and undoes; Callie asks before
removing a dated plan; a Settings exclusion badges affected meals (docs/library.md#editing).

The Callie parts need a real model, so they run only against the live site. Locally
`AI_MODEL=test` only scripts fixed replies."""

import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import (
    GENERATION_TIMEOUT,
    Household,
    Person,
    create_account,
    generate_plan,
    next_monday,
    place_plan,
)

HOME = Household(people=[Person("Alex"), Person("Ava", "0.75")])


def ask_callie(page, text):
    page.keyboard.press("ControlOrMeta+k")
    expect(page.locator("#callie")).to_be_visible()
    page.keyboard.type(text)  # the panel's box has focus
    page.keyboard.press("Enter")
    panel = page.locator("#callie")
    expect(panel.get_by_text(text).last).to_be_visible()
    return panel


@waits_on(163, 162)
def test_manual_eaters_change_undo_and_history(site):
    page = site.new_page()
    create_account(page, HOME)
    url = generate_plan(site, page)
    page.goto(url)
    main = page.get_by_role("main")
    expect(main.get_by_text(re.compile(r"1¾ servings")).first).to_be_visible()

    # Open the first meal's edit popup and drop Ava.
    main.get_by_role("button", name=re.compile(r"Edit|Change", re.I)).first.click()
    page.get_by_role("link", name=re.compile(r"Who's eating|Eaters", re.I)).first.click()
    page.get_by_label("Ava").uncheck()
    page.get_by_role("button", name="Save").click()
    expect(main.get_by_text(re.compile(r"^1 serving")).first).to_be_visible()

    page.get_by_role("button", name="History").first.click()
    expect(page.get_by_text(re.compile(r"You", re.I)).first).to_be_visible()

    page.get_by_role("button", name="Undo").first.click()
    expect(main.get_by_text(re.compile(r"1¾ servings")).first).to_be_visible()


@pytest.mark.hosted_only
@waits_on(163, 164)
def test_callie_makes_tuesday_vegetarian_and_undoes(site):
    page = site.new_page()
    create_account(page, HOME)
    url = generate_plan(site, page)
    place_plan(page, url, next_monday())
    page.goto("/planner/")
    panel = ask_callie(page, "Make Tuesday vegetarian")
    reply = panel.get_by_text(re.compile(r"Tuesday", re.I)).last
    expect(reply).to_be_visible(timeout=GENERATION_TIMEOUT)
    ask_callie(page, "Undo that")
    expect(panel.get_by_text(re.compile(r"undid|undone|restored|back", re.I)).last).to_be_visible(
        timeout=GENERATION_TIMEOUT
    )


@pytest.mark.hosted_only
@waits_on(163, 164)
def test_callie_asks_before_removing_a_dated_plan(site):
    page = site.new_page()
    create_account(page, HOME)
    url = generate_plan(site, page)
    place_plan(page, url, next_monday())
    page.goto("/planner/")
    panel = ask_callie(page, "Remove next week's plan from my calendar")
    confirm = panel.get_by_role("button", name="Confirm")
    expect(confirm).to_be_visible(timeout=GENERATION_TIMEOUT)
    # Nothing is removed until Confirm.
    page.goto("/planner/")
    page.get_by_role("link", name=re.compile(r"Next week", re.I)).first.click()
    expect(page.get_by_text("Nothing planned this week")).to_have_count(0)


@waits_on(163, 130)
def test_settings_exclusion_badges_meals(site):
    page = site.new_page()
    create_account(page, HOME)
    url = generate_plan(site, page)

    # Add the first ingredient of the plan's groceries as a firm exclusion.
    page.goto(url)
    page.get_by_role("main").locator("label").filter(
        has_text=re.compile(r"^\s*Groceries\s*$")
    ).first.click()
    first = page.get_by_role("main").get_by_role("listitem").first
    name = re.split(r"\s{2,}|\d", first.inner_text().strip())[0].strip()

    page.goto("/settings/allergens/")
    page.get_by_label("Add a food to avoid").first.fill(name)
    page.get_by_role("button", name=re.compile(r"^Add")).first.click()
    page.get_by_role("button", name="Save", exact=True).click()

    page.goto(url)
    expect(
        page.get_by_text(re.compile(r"breaks|can't eat|restriction", re.I)).first
    ).to_be_visible()
