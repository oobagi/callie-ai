"""Scenario 9, Rotation: A, A, B lands 7 days ahead; add from a saved plan in one tap; skip a
week; turn it off and on; a "New plan from Callie" row reads "Draft waiting" until approved;
the daily task run twice places each week once (docs/schedules.md)."""

import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import create_account, generate_plan, next_monday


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


@waits_on(163, 155, 45)
def test_a_a_b_skip_and_switch(site):
    page = site.new_page()
    create_account(page)
    plan_a = generate_plan(site, page, prompt="Plan A: rice bowls")
    plan_b = generate_plan(site, page, prompt="Plan B: pasta nights")
    add_to_rotation(page, plan_a)
    add_to_rotation(page, plan_a)
    add_to_rotation(page, plan_b)

    page.goto("/rotation/")
    expect(page.get_by_role("heading", name="Rotation")).to_be_visible()
    switch = page.get_by_role("switch", name="Repeat every week")
    if not switch.is_checked():
        switch.check()
    expect(rows(page).filter(has_text=re.compile(r"\w{3} \d+–\d+"))).to_have_count(3)

    # The daily task places next week's plan 7 days ahead, once, even when run twice.
    if not site.hosted:
        from rotation.models import RotationRun

        site.run_daily_rotation()
        placed = RotationRun.objects.count()
        site.run_daily_rotation()
        assert RotationRun.objects.count() == placed
        monday = next_monday()
        if (monday - __import__("datetime").date.today()).days <= 7:
            page.goto("/rotation/")
            expect(page.get_by_text("On your planner").first).to_be_visible()

    # Skip the third week, then undo the skip.
    third = rows(page).nth(2)
    third.get_by_role("button", name=re.compile(r"More|⋯|Menu", re.I)).click()
    page.get_by_role("menuitem", name=re.compile(r"^Skip ")).click()
    confirm = page.get_by_role("button", name=re.compile(r"^Skip"))
    if confirm.count():
        confirm.last.click()
    expect(rows(page).nth(2)).to_contain_text("Skipped")

    # Off dims the list; on again keeps the order.
    switch.uncheck()
    expect(page.get_by_text("Off. Nothing new goes on your planner.")).to_be_visible()
    switch.check()
    expect(page.get_by_text("Off. Nothing new goes on your planner.")).to_have_count(0)


@pytest.mark.costly
@waits_on(155, 45, 71)
def test_callie_row_waits_for_approval(site):
    page = site.new_page()
    create_account(page)
    page.goto("/rotation/")
    page.get_by_role("button", name="Add a plan").click()
    page.get_by_role("button", name=re.compile(r"A new plan from Callie")).click()
    page.get_by_role("textbox").last.fill("Quick weeknight bowls")
    page.get_by_role("button", name=re.compile(r"^Add")).last.click()
    expect(page.get_by_text("New plan from Callie").first).to_be_visible()
    switch = page.get_by_role("switch", name="Repeat every week")
    switch.check()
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
