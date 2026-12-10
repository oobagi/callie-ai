"""Scenario 5, Edit: change a meal's eaters by hand; Callie edits and undoes; Callie asks before
removing a dated plan; a Settings exclusion badges affected meals (docs/library.md#editing).

The Callie parts need a real model, so they run only against the live site. Locally
`AI_MODEL=test` only scripts fixed replies."""

import datetime
import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import GENERATION_TIMEOUT, ask_callie, day_meals, next_monday, place_plan, plan_account

MEAT = re.compile(
    r"chicken|beef|pork|turkey|lamb|bacon|sausage|ham\b|tuna|salmon|cod|fish|shrimp", re.I
)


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
def test_settings_exclusion_badges_meals(site):
    """Diet changes later: placed meals that now break an exclusion show a warning badge
    (docs/onboarding.md#saving-and-later-changes)."""
    page = site.new_page()
    _, plan = plan_account(site, page)
    monday = next_monday()
    place_plan(page, plan, monday)
    page.goto("/settings/allergens/")
    everyone = page.get_by_role("group", name="Everyone")
    everyone.locator("label").filter(has_text=re.compile(r"^\s*Fish\s*$")).click()
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("status").filter(has_text=re.compile(r"saved", re.I))).to_be_visible()

    page.goto(plan)
    expect(page.get_by_text("Check diet").first).to_be_visible()

    badged, clean = 0, 0
    for offset in range(7):
        day = monday + datetime.timedelta(days=offset)
        if not day_meals(page, day):
            continue
        rows = page.get_by_role("main").get_by_role("listitem")
        tuna = rows.filter(has=page.get_by_role("link", name="Tuna pasta salad", exact=True))
        soup = rows.filter(has=page.get_by_role("link", name="Red lentil soup", exact=True))
        warning = re.compile(r"^Diet\s*:.*fish", re.I)
        for row in tuna.all():
            expect(row.get_by_role("button", name=warning)).to_be_visible()
            badged += 1
        for row in soup.all():
            expect(row.get_by_role("button", name=warning)).to_have_count(0)
            clean += 1
    assert badged, "no placed Tuna pasta salad to check"
    assert clean, "no placed Red lentil soup to compare"
