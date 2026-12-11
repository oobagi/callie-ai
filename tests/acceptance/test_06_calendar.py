"""Scenario 6, Calendar: place the saved plan in two weeks, each with its own shopping lines and
prep; a recipe on a taken slot with Keep existing, Replace, and Keep both; Undo brings back the
replaced meal (docs/library.md#calendar-placement).

Locally the saved plan is the `sample_plan` fixture: Day 1 dinner is the chicken rice bowl.
Hosted it's a generated plan, so Sunday also has breakfast and lunch; the checks compare the
whole day."""

import re

import pytest
from playwright.sync_api import expect

from .flows import (
    RICE_LINE,
    assert_replaced,
    day_meals,
    next_sunday,
    open_prep,
    open_shopping,
    place_plan,
    place_recipe,
    plan_account,
    recipe_pk,
)

SOUP = "Red lentil soup"  # a seed recipe, not one of the sample plan's own


@pytest.mark.costly
def test_two_weeks_each_with_own_shopping_and_prep(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    week1, week2 = next_sunday(1), next_sunday(2)
    place_plan(page, plan, week1)
    place_plan(page, plan, week2)

    first, second = day_meals(page, week1), day_meals(page, week2)
    assert first and first == second, (first, second)

    # Shopping: each Sunday has its own section with that week's rice. Shopping weeks run Monday
    # to Sunday, so week 2's list also holds week 1's midweek cook dates; count only the Sunday.
    # The sample plan has one rice line; a generated plan can need more than one kind.
    counts = []
    for sunday in (week1, week2):
        main = open_shopping(page, sunday)
        section = main.get_by_role(
            "region", name=f"{sunday:%A}, {sunday:%b} {sunday.day}", exact=True
        )
        expect(section.get_by_role("link", name=RICE_LINE).first).to_be_visible()
        counts.append(section.get_by_role("link", name=RICE_LINE).count())
    assert counts[0] == counts[1] and (site.hosted or counts[0] == 1), counts

    # Prep: each week has its own steps and its own progress.
    steps = open_prep(page, week1)
    total = steps.get_by_role("checkbox").count()
    assert total > 0
    steps.get_by_role("checkbox").first.check()
    expect(page.get_by_role("heading", name=f"1 of {total} done")).to_be_visible()
    open_prep(page, week2)
    expect(page.get_by_role("heading", name=f"0 of {total} done")).to_be_visible()


@pytest.mark.costly
def test_clash_keep_existing_and_keep_both(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)
    original = day_meals(page, sunday)
    assert original, original
    soup = recipe_pk(page, SOUP)

    # Keep existing: the same plan again over that week keeps every meal already there.
    page.goto(f"{plan}place/?start={sunday:%Y-%m-%d}")
    keep = page.locator("label").filter(has_text=re.compile(r"^\s*Keep existing\s*$"))
    expect(keep.first).to_be_visible()
    for i in range(keep.count()):
        keep.nth(i).click()
    page.get_by_role("button", name="Place", exact=True).last.click()
    expect(page.get_by_role("alert")).to_contain_text("Nothing to place")
    assert day_meals(page, sunday) == original

    # Keep both: the soup joins the dinner in the slot.
    place_recipe(page, soup, sunday, choice="Keep both")
    assert sorted(day_meals(page, sunday)) == sorted([*original, SOUP])


@pytest.mark.costly
def test_replace_takes_the_old_meal_off(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)
    before = day_meals(page, sunday)
    place_recipe(page, recipe_pk(page, SOUP), sunday, choice="Replace")
    assert_replaced(before, day_meals(page, sunday), SOUP)


@pytest.mark.costly
def test_undo_brings_back_the_replaced_meal(site):
    """Replace is a change in the old plan's history; its Undo is on the dated plan page."""
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)
    before = day_meals(page, sunday)
    place_recipe(page, recipe_pk(page, SOUP), sunday, choice="Replace")
    assert_replaced(before, day_meals(page, sunday), SOUP)

    page.goto(f"/planner/?date={sunday:%Y-%m-%d}")
    page.get_by_role("link", name=re.compile(r"^Sample week|^.+, \w{3} \d+[–-]\d+")).first.click()
    page.get_by_role("button", name="Undo").first.click()
    assert sorted(day_meals(page, sunday)) == sorted([*before, SOUP])
