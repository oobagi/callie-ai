"""Scenario 10, Ownership and limits: another household's IDs reveal and change nothing; a second
AI run while one runs is refused; a free-trial household's second plan is refused, and so is a
demo household's 6th plan of the week (docs/accounts.md#household-ownership, docs/ai.md#limits)."""

import re

import pytest
from playwright.sync_api import expect

from .flows import (
    ask_callie,
    create_account,
    csrf_post,
    day_meals,
    generate_plan,
    next_sunday,
    place_plan,
    plan_account,
    plan_id,
)


@pytest.mark.costly  # one Callie turn on the live site
def test_another_households_callie_turn_reveals_and_changes_nothing(site):
    owner = site.new_page()
    create_account(owner)
    owner.goto("/planner/")
    ask_callie(owner, "What's on my plan this week?")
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


@pytest.mark.costly
def test_another_households_plans_are_not_found(site):
    owner = site.new_page()
    _, plan = plan_account(site, owner)
    sunday = next_sunday()
    place_plan(owner, plan, sunday)
    pk = plan_id(plan)
    owner.goto(f"/planner/?date={sunday:%Y-%m-%d}")
    bar = owner.get_by_role("link", name=re.compile(r", \w{3} \d+[–-]\d+$")).first
    bar.click()
    dated = int(re.search(r"/plans/dated/(\d+)/", owner.url).group(1))
    before = day_meals(owner, sunday)
    owner.goto(plan)
    name = owner.get_by_role("heading", level=1).inner_text()  # "Sample week" locally

    stranger = site.new_page()
    create_account(stranger)
    stranger.goto("/planner/")
    for path in (f"/plans/{pk}/", f"/plans/{pk}/place/", f"/plans/dated/{dated}/"):
        response = stranger.goto(path)
        assert response.status == 404, (path, response.status)
        expect(stranger.get_by_text(name)).to_have_count(0)
    for action in ("favorite", "duplicate", "archive", "rename", "undo"):
        assert csrf_post(stranger, f"/plans/{pk}/{action}/", {"name": "Mine now"}) == 404, action
    assert csrf_post(stranger, f"/plans/dated/{dated}/unplace/") == 404
    assert csrf_post(stranger, f"/plans/{pk}/place/", {"start": f"{sunday:%Y-%m-%d}"}) == 404

    # The owner's plan is untouched.
    owner.goto(plan)
    expect(owner.get_by_role("heading", level=1)).to_have_text(name)
    assert day_meals(owner, sunday) == before
    owner.goto("/planner/saved/")
    expect(owner.get_by_text(re.compile(r"copy", re.I))).to_have_count(0)


@pytest.mark.costly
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
@pytest.mark.trial  # tests lift the trial (tests/conftest.py); this one keeps it
def test_second_plan_on_the_free_trial_is_refused(site):
    page = site.new_page()
    create_account(page)
    generate_plan(site, page, save=False)
    page.goto("/generate/")
    if page.get_by_role("button", name="Generate plan").count():
        page.get_by_role("button", name="Generate plan").click()
    expect(page.get_by_text("You've used your free plan", exact=True)).to_be_visible()


@pytest.mark.local_only  # hosted needs a demo household and 5 real generations
def test_sixth_plan_of_the_week_is_refused(site):
    page = site.new_page()
    create_account(page)
    for _ in range(5):
        generate_plan(site, page, save=False)
    page.goto("/generate/")
    if page.get_by_role("button", name="Generate plan").count():
        page.get_by_role("button", name="Generate plan").click()
    expect(page.get_by_text(re.compile(r"You've used all \d+ plans this week"))).to_be_visible()
