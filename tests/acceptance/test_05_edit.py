"""Scenario 5, Edit: change a meal's eaters by hand; Callie edits and undoes; Callie asks before
removing a dated plan; a Settings exclusion badges affected meals (docs/library.md#editing).

The Callie parts need a real model, so they run only against the live site. Locally
`AI_MODEL=test` only scripts fixed replies."""

import datetime
import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import GENERATION_TIMEOUT, day_meals, next_monday, place_plan, plan_account

MEAT = re.compile(
    r"chicken|beef|pork|turkey|lamb|bacon|sausage|ham\b|tuna|salmon|cod|fish|shrimp", re.I
)


def ask_callie(page, text):
    page.keyboard.press("ControlOrMeta+k")
    panel = page.locator("#callie")
    expect(panel).to_be_visible()
    page.keyboard.type(text)  # the panel's box has focus
    page.keyboard.press("Enter")
    expect(panel.get_by_text(text).last).to_be_visible()
    return panel


def wait_until_done(panel):
    """A Callie turn has ended when its working row is gone."""
    expect(panel.get_by_text("Getting started")).to_have_count(0, timeout=GENERATION_TIMEOUT)
    expect(panel.locator("[aria-busy='true']")).to_have_count(0, timeout=GENERATION_TIMEOUT)


@pytest.mark.costly
@waits_on("PR #162")
def test_manual_eaters_change_undo_and_history(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    page.goto(plan)
    prep_tab = (
        page.get_by_role("main").locator("label").filter(has_text=re.compile(r"^\s*Prep\s*$"))
    )

    page.get_by_role("link", name=re.compile(r"^Dinner Chicken and vegetable rice bowl")).click()
    page.get_by_role("link", name=re.compile(r"Who's eating", re.I)).first.click()
    page.get_by_role("group", name="Who's eating").locator("label").filter(has_text="Lily").click()
    page.get_by_role("button", name="Save", exact=True).click()

    page.goto(plan)
    prep_tab.first.click()
    expect(
        page.get_by_text(re.compile(r"Chicken and vegetable rice bowl \(2\.5 servings\)"))
    ).to_be_visible()
    history = page.get_by_role("region", name="History")
    expect(history.get_by_role("listitem").first).to_contain_text("You")
    expect(history.get_by_role("listitem").first).to_contain_text(re.compile(r"eat", re.I))

    page.get_by_role("button", name="Undo").first.click()
    page.goto(plan)
    prep_tab.first.click()
    expect(
        page.get_by_text(re.compile(r"Chicken and vegetable rice bowl \(3 servings\)"))
    ).to_be_visible()


@pytest.mark.costly
@pytest.mark.hosted_only
@waits_on("PR #163")
def test_callie_makes_tuesday_vegetarian_and_undoes(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    monday = next_monday()
    tuesday = monday + datetime.timedelta(days=1)
    place_plan(page, plan, monday)
    before = day_meals(page, tuesday)
    assert before, "the placed plan has no Tuesday meals"

    page.goto(f"/planner/?date={tuesday:%Y-%m-%d}")
    panel = ask_callie(page, f"Make {tuesday:%A %B} {tuesday.day} vegetarian")
    wait_until_done(panel)
    after = day_meals(page, tuesday)
    assert after != before, "Tuesday didn't change"
    assert not [name for name in after if MEAT.search(name)], after

    page.goto(f"/planner/?date={tuesday:%Y-%m-%d}")
    panel = ask_callie(page, "Undo that")
    wait_until_done(panel)
    assert day_meals(page, tuesday) == before


@pytest.mark.costly
@pytest.mark.hosted_only
@waits_on("PR #163")
def test_callie_asks_before_removing_a_dated_plan(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    monday = next_monday()
    place_plan(page, plan, monday)
    before = day_meals(page, monday)

    page.goto("/planner/")
    panel = ask_callie(page, f"Remove the plan that starts {monday:%A %B} {monday.day}")
    expect(panel.get_by_role("button", name="Confirm")).to_be_visible(timeout=GENERATION_TIMEOUT)
    # Nothing comes off the calendar until Confirm.
    assert day_meals(page, monday) == before


@pytest.mark.costly
@waits_on("PR #130")
def test_settings_exclusion_badges_meals(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    page.goto("/settings/allergens/")
    page.get_by_role("group", name="Everyone").locator("label").filter(has_text="Fish").click()
    page.get_by_role("button", name="Save", exact=True).click()

    page.goto(plan)
    tuna = page.get_by_role("link", name=re.compile(r"^Lunch Tuna pasta salad"))
    expect(tuna).to_contain_text(re.compile(r"fish|can't eat|restriction|diet", re.I))
    soup = page.get_by_role("link", name=re.compile(r"^Dinner Red lentil soup"))
    expect(soup).not_to_contain_text(re.compile(r"fish", re.I))
