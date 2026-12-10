"""The Callie panel's turn states (#66b): the card's Undo, limits that say which and when, a
failed turn's Retry, the delete-account password card, and the page parts for live updates."""

import datetime
import json

import pytest
from django.urls import reverse

from accounts.services import create_account
from ai import turns, views
from ai.limits import one_job_limit, weekly_budget_limit, weekly_plans_limit
from ai.models import RunState
from catalog.models import Equipment
from planning.models import Meal, PlanChange
from tests.helpers import sample_plan
from tests.test_recipes import make_recipe, rule  # noqa: F401 (fixture)
from tests.test_settings import answers

from .test_chat_views import finish, send, turn
from .test_plan_tools import scripted, start, two_edits


@pytest.fixture
def owner_client(client, home):
    client.force_login(home.owner)
    return client


@pytest.mark.django_db(transaction=True)
def test_the_cards_undo_restores_the_turn_and_refreshes_the_page(monkeypatch, client):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Drop the snack and set servings"))
    client.force_login(sp.household.owner)
    undo_url = reverse("ai:chat_undo", args=[run.pk])

    html = client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Undo reverts this turn" in html
    assert f'hx-post="{undo_url}"' in html

    response = client.post(undo_url, HTTP_HX_REQUEST="true")
    html = response.content.decode()
    assert response.status_code == 200
    assert f'id="callie-turn-{run.pk}"' in html
    assert "Undone. Your plan is back to how it was." in html
    assert "Undo reverts this turn" not in html
    changed = json.loads(response["HX-Trigger"])["callie:changed"]["changed"]
    assert "plan" in changed
    assert Meal.objects.filter(pk=7004).exists()
    assert not PlanChange.objects.filter(run=run).exists()

    # A second press says so and changes nothing.
    again = client.post(undo_url, HTTP_HX_REQUEST="true").content.decode()
    assert "Nothing to undo." in again


@pytest.mark.django_db
def test_a_plans_limit_says_which_and_when_it_frees_up(owner_client, home, monkeypatch):
    def refuse(*args, **kwargs):
        raise weekly_plans_limit()

    monkeypatch.setattr(views, "start_turn", refuse)
    monkeypatch.setattr(views, "week_start", lambda household: datetime.date(2026, 11, 16))
    html = send(owner_client, "Plan next week").content.decode()
    assert "Plan next week" in html
    assert "You&#x27;ve used this week&#x27;s 5 plans" in html
    assert "Plans free up Monday, Nov 23. Chat and edits still work." in html
    assert "lucide.svg#gauge" in html


@pytest.mark.django_db
def test_the_budget_limit_says_when_it_frees_up(owner_client, home, monkeypatch):
    def refuse(*args, **kwargs):
        raise weekly_budget_limit()

    monkeypatch.setattr(views, "start_turn", refuse)
    monkeypatch.setattr(views, "week_start", lambda household: datetime.date(2026, 12, 7))
    html = send(owner_client, "Swap dinners").content.decode()
    assert "You&#x27;ve used this week&#x27;s Callie budget" in html
    assert "Callie frees up Monday, Dec 14." in html


@pytest.mark.django_db
def test_a_turn_stopped_by_the_budget_shows_the_limit_not_retry(owner_client, home):
    run = finish(turn(home))
    run.state = RunState.FAILED
    run.error = weekly_budget_limit().message
    run.save(update_fields=["state", "error"])
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "You&#x27;ve used this week&#x27;s Callie budget" in html
    assert "Retry" not in html


@pytest.mark.django_db
def test_a_failed_turn_offers_retry_with_the_same_message_and_context(owner_client, home):
    run = finish(turn(home, "Swap Tue and Thu"))
    run.state = RunState.FAILED
    run.error = "Moving Sesame soba didn't finish."
    run.request = {**run.request, "context": {"page": "planner"}}
    run.tool_calls = [
        {"tool": "swap", "summary": "Moved Burrito bowl to Tuesday", "changed": ["plan"]}
    ]
    run.save(update_fields=["state", "error", "request", "tool_calls"])
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Callie stopped after 1 change" in html
    assert "Moving Sesame soba didn&#x27;t finish." in html
    assert "Retry" in html
    assert 'name="text" value="Swap Tue and Thu"' in html
    assert 'name="context" value="{&quot;page&quot;: &quot;planner&quot;}"' in html

    # Retry sends it again as a new turn with the same context.
    response = send(owner_client, "Swap Tue and Thu", {"page": "planner"})
    assert response.status_code == 200
    latest = home.ai_runs.order_by("-id").first()
    assert latest.pk != run.pk and latest.request["context"] == {"page": "planner"}


@pytest.mark.django_db
def test_one_job_limit_on_confirm_says_so(owner_client, home, monkeypatch):
    run = finish(turn(home, "confirm-test"))

    def refuse(*args, **kwargs):
        raise one_job_limit()

    monkeypatch.setattr(views, "confirm_turn", refuse)
    html = owner_client.post(
        reverse("ai:chat_answer", args=[run.pk]), {"approve": "yes"}, HTTP_HX_REQUEST="true"
    ).content.decode()
    assert "Callie is already working on a request" in html
    assert "Needs your OK" in html


def waiting_for_delete(home):
    run = finish(turn(home, "Delete my account"))
    run.state = RunState.WAITING
    run.pending_confirmation = {
        "messages": [],
        "calls": [
            {
                "id": "call-1",
                "tool": "delete_account",
                "arguments": {},
                "question": "Delete your account and your household?",
                "password": True,
            }
        ],
    }
    run.save(update_fields=["state", "pending_confirmation"])
    return run


@pytest.mark.django_db
def test_the_delete_account_card_asks_for_the_password_in_the_app(owner_client, home):
    run = waiting_for_delete(home)
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Delete your account?" in html
    assert "Enter your password to confirm." in html
    assert 'type="password"' in html and 'name="password"' in html
    assert "Typed here, never sent to Callie." in html
    assert "btn-danger" in html and "Delete account" in html

    # The password goes to the app's confirm view, which checks it; a wrong one stays here.
    home.owner.set_password("right-password-1")
    home.owner.save()
    owner_client.force_login(home.owner)
    html = owner_client.post(
        reverse("ai:chat_answer", args=[run.pk]),
        {"approve": "yes", "password": "wrong-password"},
        HTTP_HX_REQUEST="true",
    ).content.decode()
    assert "That isn&#x27;t your password." in html
    run.refresh_from_db()
    assert run.state == RunState.WAITING
    assert "wrong-password" not in json.dumps(run.pending_confirmation)
    assert "wrong-password" not in json.dumps(run.request)


@pytest.mark.django_db
def test_the_panel_carries_the_banner_and_the_dock_its_status(owner_client):
    html = owner_client.get(reverse("planning:planner")).content.decode()
    assert 'id="callie-live-banner"' in html
    assert "data-callie-banner-refresh" in html
    assert "data-callie-status" in html
    assert 'data-callie-refresh="plan"' in html


@pytest.mark.django_db
def test_an_email_change_card_asks_for_the_password_too(owner_client, home):
    run = waiting_for_delete(home)
    call = run.pending_confirmation["calls"][0]
    call.update(tool="change_login_email", question="Change your login email to new@example.com?")
    run.save(update_fields=["pending_confirmation"])
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Change your login email to new@example.com?" in html
    assert "Enter your password to confirm." in html
    assert 'name="password"' in html
    assert "Delete account" not in html and "btn-danger" not in html


@pytest.mark.django_db
def test_recipe_settings_and_nutrition_pages_mark_what_a_turn_refreshes(client, rule):  # noqa: F811
    user = onboarded()
    client.force_login(user)
    recipe, _ = make_recipe("soba", rule, owner=user.household, title="Sesame soba")
    html = client.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    assert html.count('data-callie-refresh="recipes"') >= 4
    html = client.get(reverse("planning:nutrition")).content.decode()
    assert 'data-callie-refresh="plan household"' in html
    household_url = reverse("accounts:settings_section", args=["household"])
    for url in (reverse("accounts:settings"), household_url):
        html = client.get(url).content.decode()
        assert 'data-callie-refresh="household account"' in html


def onboarded():
    """An account with a finished onboarding, as the settings pages need."""
    Equipment.objects.get_or_create(slug="oven", defaults={"name": "Oven"})
    return create_account(answers(), "settings@example.com", "a-long-password-1", name="Jaden")


@pytest.mark.django_db(transaction=True)
def test_the_undone_note_survives_a_reload(monkeypatch, client):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Drop the snack and set servings"))
    client.force_login(sp.household.owner)
    client.post(reverse("ai:chat_undo", args=[run.pk]), HTTP_HX_REQUEST="true")

    for url in (reverse("ai:chat_turn", args=[run.pk]), reverse("ai:chat_thread")):
        html = client.get(url).content.decode()
        assert "Undone. Your plan is back to how it was." in html
        assert "Undo reverts this turn" not in html


def logged(run, *calls):
    """Give a finished turn these (tool, summary, changed) steps."""
    run.tool_calls = [
        {
            "tool": tool,
            "arguments": {},
            "result": {},
            "caller": "Callie",
            "summary": summary,
            "changed": changed,
        }
        for tool, summary, changed in calls
    ]
    run.save(update_fields=["tool_calls"])
    return run


@pytest.mark.django_db
def test_the_card_says_where_to_change_back_what_undo_keeps(owner_client, home):
    run = finish(turn(home, "Tidy up"))
    logged(
        run,
        ("add_to_rotation", "Added Fall week to the rotation", ["rotation"]),
        ("set_cook_days", "Set cook days to Sunday", ["household"]),
        ("add_exclusion", "Added a peanut allergy", ["household", "plan"]),
    )
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Rotation and settings changes stay. Change them in Rotation or Settings." in html
    assert "Undo reverts this turn" not in html
    assert reverse("ai:chat_undo", args=[run.pk]) not in html

    # Plan steps keep their shopping, so only a shopping-only step names Shopping.
    logged(
        run,
        ("archive_saved_plan", "Archived Fall week", ["library"]),
        ("remove_plan", "Removed Week from the calendar", ["plan", "shopping"]),
        ("check_shopping_items", "Checked off 2 items", ["shopping"]),
        ("create_recipe", "Made Chili", ["recipes"]),
    )
    assert turns.kept_note(run) == (
        "Saved plan, shopping, and recipe changes stay. Change them in Saved plans, Shopping, "
        "or Recipes."
    )
    # Turn Undo, the plan's Undo, and unsaved drafts say nothing.
    logged(
        run,
        ("delete_meal", "Removed the snack", ["plan", "shopping"]),
        ("build_plan", "Built a draft", ["library"]),
        ("generate_plan", "Made a draft", ["library"]),
        ("rework_plan", "Reworked the draft", ["library"]),
        ("undo_plan_change", "Undid the last change", ["plan", "shopping"]),
    )
    assert turns.kept_note(run) == ""


def test_undoable_tools_are_real_tools():
    from ai.tools import callie_tools, chat_tools

    names = set(callie_tools.tools) | set(chat_tools.tools)
    assert turns.UNDOABLE_TOOLS | turns.QUIET_TOOLS <= names


@pytest.mark.django_db(transaction=True)
def test_undo_next_to_a_rotation_change_says_the_rotation_stays(monkeypatch, client):
    sp = sample_plan()
    scripted(monkeypatch, two_edits(sp))
    run = finish(start(sp.household, "Two edits"))
    run.tool_calls = [
        *run.tool_calls,
        {
            "tool": "add_to_rotation",
            "arguments": {},
            "result": {},
            "caller": "Callie",
            "summary": "Added Fall week to the rotation",
            "changed": ["rotation"],
        },
    ]
    run.save(update_fields=["tool_calls"])
    client.force_login(sp.household.owner)
    html = client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Rotation changes stay. Change them in Rotation." in html
    assert reverse("ai:chat_undo", args=[run.pk]) in html

    html = client.post(reverse("ai:chat_undo", args=[run.pk]), HTTP_HX_REQUEST="true")
    assert "Undone. Rotation changes stay. Change them in Rotation." in html.content.decode()
