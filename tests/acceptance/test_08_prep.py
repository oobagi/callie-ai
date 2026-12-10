"""Scenario 8, Prep: checks on a cook day survive logout; a meal past fridge life is frozen with a
thaw step the day before; one that can't be frozen warns with "Add a cook day" (docs/prep.md).

Locally the plan is the `sample_plan` fixture: red lentil soup and the sesame chicken are frozen,
and the tuna pasta salad can't be frozen and lands past its fridge life."""

import datetime
import re

import pytest
from playwright.sync_api import expect

from .flows import log_in, log_out, next_sunday, open_prep, place_plan, plan_account

DAY = datetime.timedelta(days=1)


@pytest.mark.costly
def test_checks_survive_logout(site):
    page = site.new_page()
    account, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)

    steps = open_prep(page, sunday)
    boxes = steps.get_by_role("checkbox")
    total = boxes.count()
    names = [boxes.nth(i).evaluate("e => e.labels[0].innerText.trim()") for i in (0, 1)]
    for done, name in enumerate(names, start=1):
        steps.get_by_role("checkbox", name=name, exact=True).first.check()
        expect(page.get_by_role("heading", name=f"{done} of {total} done")).to_be_visible()

    log_out(page)
    log_in(page, account)
    steps = open_prep(page, sunday)
    expect(page.get_by_role("heading", name=f"2 of {total} done")).to_be_visible()
    for name in names:
        expect(steps.get_by_role("checkbox", name=name, exact=True).first).to_be_checked()


@pytest.mark.costly
def test_frozen_meal_thaws_the_day_before(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)

    if site.hosted:
        frozen = _frozen_from_pages(page, sunday)
    else:
        from planning.models import Meal

        frozen = list(
            Meal.objects.filter(is_frozen=True).values_list("date", "recipe_version__title")
        )
    assert frozen, "nothing in the plan was frozen"
    for date, title in frozen:
        steps = open_prep(page, date - DAY)
        thaw = steps.get_by_role("checkbox", name=re.compile(rf"^Thaw {re.escape(title)}", re.I))
        expect(thaw).to_be_visible()
        # Not on the day it's eaten: the day before.
        steps = open_prep(page, date)
        expect(
            steps.get_by_role("checkbox", name=re.compile(rf"^Thaw {re.escape(title)}", re.I))
        ).to_have_count(0)


def _frozen_from_pages(page, sunday):
    """Hosted: find thaw steps by walking the week's prep pages."""
    found = []
    for offset in range(1, 8):
        day = sunday + offset * DAY
        steps = open_prep(page, day)
        for name in steps.get_by_role("checkbox", name=re.compile(r"^Thaw ")).all_inner_texts():
            title = re.sub(r"^Thaw (.+?) in the fridge.*$", r"\1", name.strip())
            found.append((day + DAY, title))
    return found


@pytest.mark.costly
def test_cant_freeze_warns_add_a_cook_day(site):
    page = site.new_page()
    _, plan = plan_account(site, page)
    sunday = next_sunday()
    place_plan(page, plan, sunday)
    open_prep(page, sunday)
    warning = page.get_by_role("status").filter(has_text="can't be frozen")
    expect(warning.first).to_be_visible()
    expect(warning.first).to_contain_text("Add a cook day")
    if not site.hosted:
        expect(warning.first).to_contain_text("Tuna pasta salad")
