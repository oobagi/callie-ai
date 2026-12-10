"""Scenario 10, Ownership and limits: another household's IDs reveal and change nothing; a second
AI run while one runs is refused, and so is the 6th plan of the week
(docs/accounts.md#household-ownership, docs/ai.md#limits)."""

import re

import pytest
from playwright.sync_api import expect

from .conftest import waits_on
from .flows import create_account, csrf_post, generate_plan, plan_id


def test_another_households_callie_turn_reveals_and_changes_nothing(site):
    owner = site.new_page()
    create_account(owner)
    owner.goto("/planner/")
    owner.keyboard.press("ControlOrMeta+k")
    expect(owner.locator("#callie")).to_be_visible()
    owner.keyboard.type("What's on my plan this week?")  # the panel's box has focus
    owner.keyboard.press("Enter")
    turn = owner.locator("[id^='callie-turn-']").first
    expect(turn).to_be_attached()
    theirs = int(turn.get_attribute("id").rsplit("-", 1)[1])

    stranger = site.new_page()
    create_account(stranger)
    stranger.goto("/planner/")
    for path in (f"/ai/chat/turns/{theirs}/", f"/ai/chat/turns/{theirs}/view/"):
        response = stranger.context.request.get(site.url + path)
        assert response.status == 404, (path, response.status)
        assert "plan this week" not in response.text()
    assert csrf_post(stranger, f"/ai/runs/{theirs}/cancel/") == 404
    assert csrf_post(stranger, f"/ai/chat/turns/{theirs}/undo/") == 404

    if not site.hosted:
        from ai.models import GenerationRun, RunState

        assert GenerationRun.objects.get(pk=theirs).state != RunState.CANCELLED


@waits_on(163)
def test_another_households_plan_is_not_found(site):
    owner = site.new_page()
    create_account(owner)
    plan = generate_plan(site, owner)
    pk = plan_id(plan)

    stranger = site.new_page()
    create_account(stranger)
    response = stranger.goto(f"/plans/{pk}/")
    assert response.status == 404
    for action in ("favorite", "duplicate", "archive", "rename"):
        assert csrf_post(stranger, f"/plans/{pk}/{action}/", {"name": "Mine now"}) == 404
    owner.goto(plan)
    expect(owner.get_by_text("Mine now")).to_have_count(0)
    expect(owner).to_have_url(re.compile(rf"/plans/{pk}/$"))


@waits_on(163)
def test_second_run_while_one_runs_is_refused(site):
    page = site.new_page()
    create_account(page)
    page.goto("/generate/")
    page.get_by_role("button", name="Generate plan").click()
    expect(page).to_have_url(re.compile(r"/generate/\d+/"))
    # Locally the run waits for the worker; hosted, a real model takes far longer than this.
    page.goto("/generate/")
    expect(page.get_by_text("Callie is already making a plan")).to_be_visible()
    site.run_worker()


@pytest.mark.costly
@waits_on(163)
def test_sixth_plan_of_the_week_is_refused(site):
    page = site.new_page()
    create_account(page)
    for _ in range(5):
        generate_plan(site, page, save=False)
    page.goto("/generate/")
    if page.get_by_role("button", name="Generate plan").count():
        page.get_by_role("button", name="Generate plan").click()
    expect(page.get_by_text(re.compile(r"You've used all \d+ plans this week"))).to_be_visible()
