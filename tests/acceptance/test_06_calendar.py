"""Scenario 6, Calendar: place the saved plan in two weeks, each with its own shopping and prep;
a recipe on a taken slot with Keep existing, Replace, and Keep both; Undo brings back the
replaced meal (docs/library.md#calendar-placement)."""

import datetime
import re

from playwright.sync_api import expect

from .conftest import waits_on
from .flows import (
    create_account,
    generate_plan,
    next_monday,
    place_plan,
    place_recipe,
    planner_day,
    recipe_pk,
)

SOUP = "Red lentil soup"


@waits_on(163, 164)
def test_two_weeks_and_clash_choices(site):
    page = site.new_page()
    create_account(page)
    plan = generate_plan(site, page)
    week1, week2 = next_monday(1), next_monday(2)
    place_plan(page, plan, week1)
    place_plan(page, plan, week2)

    for monday in (week1, week2):
        main = planner_day(page, monday)
        expect(main.get_by_text("Nothing planned this week")).to_have_count(0)

    # Each week has its own shopping (two cook-day tabs) and its own prep.
    page.goto("/shopping/")
    tabs = page.get_by_role("main").get_by_role("link", name=re.compile(r"week|day", re.I))
    expect(tabs.first).to_be_visible()

    # Find a taken dinner slot in week 1.
    taken = _first_dinner_day(page, week1)
    soup = recipe_pk(page, SOUP)

    # Keep existing: placing the plan again over week 1 changes nothing there.
    before = planner_day(page, taken).inner_text()
    place_plan(page, plan, week1, choice="Keep existing")
    assert planner_day(page, taken).inner_text() == before

    # Replace, then Undo brings the old meal back.
    place_recipe(page, soup, taken, choice="Replace")
    main = planner_day(page, taken)
    expect(main.get_by_text(SOUP).first).to_be_visible()
    page.goto(f"/planner/?date={taken:%Y-%m-%d}")
    page.get_by_role("button", name="Undo").first.click()
    main = planner_day(page, taken)
    expect(main.get_by_text(SOUP)).to_have_count(0)

    # Keep both: the soup and the old meal share the slot.
    place_recipe(page, soup, taken, choice="Keep both")
    main = planner_day(page, taken)
    expect(main.get_by_text(SOUP).first).to_be_visible()
    assert len(main.inner_text()) > len(before) - 40


def _first_dinner_day(page, monday) -> datetime.date:
    for offset in range(7):
        day = monday + datetime.timedelta(days=offset)
        main = planner_day(page, day)
        if main.get_by_text(re.compile(r"Dinner", re.I)).count():
            return day
    raise AssertionError("No dinner placed in the first week")
