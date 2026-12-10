"""Scenario 9, Rotation: A, A, B lands 7 days ahead; add from a saved plan in one tap; skip a
week; turn it off and on; a "New plan from Callie" row reads "Draft waiting" until approved;
the daily task run twice places each week once (docs/schedules.md).

The Rotation page is issue #45 (no PR yet), so the page steps wait on it. The daily task's
"exactly once, 7 days ahead" runs today, locally, with the rows added by the rotation services."""

import datetime
import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import day_meals, next_monday, plan_account


def add_to_rotation(page, plan_url):
    """One tap from the plan page: More actions -> Add to rotation."""
    page.goto(plan_url)
    page.get_by_role("button", name="More actions").first.click()
    page.get_by_role("menuitem", name="Add to rotation").or_(
        page.get_by_role("link", name="Add to rotation")
    ).first.click()
    expect(page.get_by_text(re.compile(r"Added to your rotation")).first).to_be_visible()


def rows(page):
    return page.get_by_role("main").get_by_role("listitem")


def _plan_b(template):
    """A second saved plan: a renamed copy of A."""
    from planning.models import ChangeSource
    from planning.services.edits import Actor
    from planning.services.library import duplicate_template, rename_template

    actor = Actor(template.household.owner, ChangeSource.MANUAL)
    return rename_template(duplicate_template(template, actor), "Plan B", actor)


@pytest.mark.local_only
def test_daily_task_twice_places_a_once_seven_days_ahead(site):
    from planning.models import MealPlan, PlanTemplate
    from rotation.models import RotationRun
    from rotation.services.edits import add_to_rotation as add_row

    page = site.new_page()
    _, plan = plan_account(site, page)
    plan_a = PlanTemplate.objects.get(pk=int(plan.strip("/").rsplit("/", 1)[1]))
    plan_b = _plan_b(plan_a)
    home = plan_a.household
    for template in (plan_a, plan_a, plan_b):
        add_row(home, template)
    rotation = home.rotation
    monday = next_monday()
    assert (monday - datetime.date.today()).days <= 7  # next Monday is always due
    rotation.is_on, rotation.started_on = True, monday  # on, as the switch leaves it
    rotation.save(update_fields=["is_on", "started_on"])

    first = site.run_daily_rotation()
    second = site.run_daily_rotation()
    assert (first, second) == (1, 0)
    [run] = RotationRun.objects.filter(rotation=rotation)
    assert run.week_start == monday
    assert run.entry.position == 0 and run.entry.template == plan_a
    placed = MealPlan.objects.filter(household=home, start_date=monday)
    assert placed.count() == 1 and placed.get().source_template == plan_a
    # The week after isn't due yet: it lands 7 days before it starts.
    assert not MealPlan.objects.filter(household=home, start_date=monday + datetime.timedelta(7))

    # And it's on the planner.
    assert day_meals(page, monday) == ["Chicken and vegetable rice bowl"]


@pytest.mark.costly
@waits_on("issue #45")
def test_rotation_page_a_a_b_skip_and_switch(site):
    page = site.new_page()
    _, plan_a = plan_account(site, page)
    add_to_rotation(page, plan_a)
    add_to_rotation(page, plan_a)
    page.goto("/planner/saved/")
    page.get_by_role("link", name=re.compile(r"Sample week|.+")).first.click()
    page.get_by_role("button", name="More actions").first.click()
    page.get_by_role("menuitem", name="Duplicate").click()
    add_to_rotation(page, page.url)

    page.goto("/rotation/")
    expect(page.get_by_role("heading", name="Rotation")).to_be_visible()
    switch = page.get_by_role("switch", name="Repeat every week")
    switch.check()
    dated = rows(page).filter(has_text=re.compile(r"\w{3} \d+[–-]\d+"))
    expect(dated).to_have_count(3)
    expect(dated.first).to_contain_text("On your planner")

    # Skip the third week, then Don't skip.
    third = dated.nth(2)
    third.get_by_role("button", name=re.compile(r"More|⋯|Menu", re.I)).click()
    page.get_by_role("menuitem", name=re.compile(r"^Skip ")).click()
    expect(dated.nth(2)).to_contain_text("Skipped")
    dated.nth(2).get_by_role("button", name=re.compile(r"More|⋯|Menu", re.I)).click()
    page.get_by_role("menuitem", name="Don't skip").click()
    expect(dated.nth(2)).not_to_contain_text("Skipped")

    # Off dims the list; on again keeps the order.
    switch.uncheck()
    expect(page.get_by_text("Off. Nothing new goes on your planner.")).to_be_visible()
    switch.check()
    expect(page.get_by_text("Off. Nothing new goes on your planner.")).to_have_count(0)
    expect(dated).to_have_count(3)


@pytest.mark.costly
@waits_on("issue #45")
def test_callie_row_waits_for_approval(site):
    page = site.new_page()
    plan_account(site, page)
    page.goto("/rotation/")
    page.get_by_role("button", name="Add a plan").click()
    page.get_by_role("button", name=re.compile(r"A new plan from Callie")).click()
    page.get_by_role("textbox").last.fill("Quick weeknight bowls")
    page.get_by_role("button", name=re.compile(r"^Add")).last.click()
    expect(page.get_by_text("New plan from Callie").first).to_be_visible()
    page.get_by_role("switch", name="Repeat every week").check()
    if site.hosted:
        pytest.skip("hosted: run the daily task by hand, then check Draft waiting (see docs)")
    site.run_daily_rotation()
    site.run_worker()
    page.goto("/rotation/")
    expect(page.get_by_text("Draft waiting").first).to_be_visible()
    page.get_by_role("link", name="Review").first.click()
    page.get_by_role("button", name=re.compile(r"Approve|Save", re.I)).first.click()
    page.goto("/rotation/")
    expect(page.get_by_text("Draft waiting")).to_have_count(0)
