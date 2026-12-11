"""Scenario 5, Edit: change a meal's eaters by hand; Callie edits and undoes; Callie asks before
removing a dated plan; a Settings exclusion badges affected meals (docs/library.md#editing).

The Callie parts need a real model, so they run only against the live site. Locally
`AI_MODEL=test` only scripts fixed replies."""

import datetime
import re

import pytest
from playwright.sync_api import expect

from .flows import (
    GENERATION_TIMEOUT,
    Household,
    Person,
    ask_callie,
    create_account,
    day_meals,
    generate_plan,
    next_monday,
    place_plan,
    plan_account,
)

MEAT = re.compile(
    r"chicken|beef|pork|turkey|lamb|bacon|sausage|ham\b|tuna|salmon|cod|fish|shrimp", re.I
)


TWO_EATERS = Household(people=[Person("Alex"), Person("Sam")])
FISH_PROMPT = "Simple dinners all week. Exactly one dinner is tuna pasta salad; no other fish."
FISH = re.compile(r"tuna|salmon|cod|fish|tilapia|sardine|anchov", re.I)
TUNA = re.compile(r"^Tuna pasta salad$")
CLEAN = re.compile(r"^Red lentil soup$")


def wait_until_done(panel):
    """A Callie turn has ended (or waits for an OK) when its card stops polling. The card polls
    from the moment the message shows, so this can't pass before the turn starts."""
    turn = panel.locator("article.chat-turn").last
    expect(turn).not_to_have_attribute("hx-get", re.compile(".*"), timeout=GENERATION_TIMEOUT)


@pytest.mark.costly
def test_manual_eaters_change_undo_and_history(site):
    """Change a dinner's eaters from the plan page menu; History names it; Undo puts it back."""
    page = site.new_page()
    _, plan = plan_account(site, page, TWO_EATERS)
    page.goto(plan)

    def open_eaters():
        meals = page.get_by_role("region", name="Meals")
        meals.get_by_role("button", name=re.compile(r"^Dinner ")).first.click()
        page.get_by_role("link", name="Eaters").first.click()
        dialog = page.get_by_role("dialog", name="Who's eating")
        expect(dialog).to_be_visible()
        return dialog

    dialog = open_eaters()
    servings = dialog.locator("p").filter(has_text=re.compile(r"^\s*Servings"))
    before = re.compile(rf"^\s*Servings\s*{re.escape(servings.inner_text().split()[-1])}\s*$")
    eaters = dialog.locator("label")
    assert eaters.count() > 1, "the household needs two eaters to drop one"
    eaters.last.click()
    dialog.get_by_role("button", name="Done").click()
    expect(dialog).to_be_hidden()

    page.goto(plan)
    history = page.get_by_role("region", name="History")
    expect(history.get_by_role("listitem").first).to_contain_text("You")
    expect(history.get_by_role("listitem").first).to_contain_text(re.compile(r"eat", re.I))
    dialog = open_eaters()
    expect(dialog.locator("p").filter(has_text=re.compile(r"^\s*Servings"))).not_to_have_text(
        before
    )
    dialog.get_by_role("button", name="Cancel").click()

    undo = page.get_by_role("button", name="Undo").first
    undo.click()
    expect(undo).to_be_hidden()
    page.goto(plan)
    dialog = open_eaters()
    expect(dialog.locator("p").filter(has_text=re.compile(r"^\s*Servings"))).to_have_text(before)


@pytest.mark.costly
@pytest.mark.hosted_only
def test_callie_makes_tuesday_vegetarian_and_undoes(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    monday = next_monday()
    tuesday = monday + datetime.timedelta(days=1)
    place_plan(page, plan, monday)
    # The model picks the dishes, so use the first day that has meat (Tuesday when it does).
    days = [tuesday] + [monday + datetime.timedelta(days=n) for n in (0, 2, 3, 4, 5, 6)]
    day, before = None, None
    for candidate in days:
        meals = day_meals(page, candidate)
        if any(MEAT.search(name) for name in meals):
            day, before = candidate, meals
            break
    assert day, "the generated plan has no day with meat"

    page.goto(f"/planner/?date={day:%Y-%m-%d}")
    panel = ask_callie(page, f"Make {day:%A %B} {day.day} vegetarian")
    wait_until_done(panel)
    after = day_meals(page, day)
    assert after != before, f"{day:%A} didn't change"
    assert not [name for name in after if MEAT.search(name)], after

    page.goto(f"/planner/?date={day:%Y-%m-%d}")
    panel = ask_callie(page, "Undo that")
    wait_until_done(panel)
    assert day_meals(page, day) == before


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
    if site.hosted:
        # The live model writes its own dishes: ask for one fish dinner to badge.
        create_account(page)
        plan = generate_plan(site, page, prompt=FISH_PROMPT)
    else:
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

    warning = re.compile(r"^Diet\s*:.*fish", re.I)
    fishy = TUNA if not site.hosted else FISH
    badged, clean = 0, 0
    for offset in range(7):
        day = monday + datetime.timedelta(days=offset)
        if not day_meals(page, day):
            continue
        for row in page.get_by_role("main").get_by_role("listitem").all():
            names = row.get_by_role("link").all_inner_texts()
            if not names:
                continue
            if any(fishy.search(name) for name in names):
                expect(row.get_by_role("button", name=warning)).to_be_visible()
                badged += 1
            elif any(CLEAN.search(name) for name in names):
                expect(row.get_by_role("button", name=warning)).to_have_count(0)
                clean += 1
            elif site.hosted and not row.get_by_role("button", name=warning).count():
                # Live dishes can hide fish (anchovies in a dressing), so only some must be clean.
                clean += 1
    assert badged, "no placed fish meal to check"
    assert clean, "no placed meal without fish to compare"
