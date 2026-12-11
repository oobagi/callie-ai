"""The Callie panel's HTML chat views (#66a): the thread, sending, polling a turn, Confirm and
Cancel, limits, escaping, and the panel on every signed-in page."""

import json

import pytest
from django.urls import reverse
from procrastinate.contrib.django.models import ProcrastinateJob

from ai.limits import week_start
from ai.models import GenerationRun, RunKind, RunState
from ai.turns import conversation_for, start_turn
from ai.work import execute_run
from tests.test_recipes import make_recipe, rule  # noqa: F401 (fixture)

from .conftest import make_household


def turn(household, text="What's left this week?"):
    return start_turn(conversation_for(household), text)


def finish(run):
    """Run the turn's job, as the worker would."""
    execute_run(run.pk)
    run.refresh_from_db()
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")
    return run


@pytest.fixture
def owner_client(client, home):
    client.force_login(home.owner)
    return client


def send(client, text, context=None):
    return client.post(
        reverse("ai:chat_send"),
        {"text": text, "context": json.dumps(context or {})},
        HTTP_HX_REQUEST="true",
    )


@pytest.mark.django_db
def test_an_empty_chat_says_hello(owner_client):
    html = owner_client.get(reverse("ai:chat_thread")).content.decode()
    assert "Hi, I'm Callie." in html
    assert "data-callie-suggest" in html


@pytest.mark.django_db
def test_sending_starts_a_turn_that_polls(owner_client, home):
    response = send(owner_client, "Swap Tuesday and Thursday dinners", {"page": "planner"})
    html = response.content.decode()
    run = GenerationRun.objects.get(household=home)
    assert response.status_code == 200
    assert run.request == {
        "text": "Swap Tuesday and Thursday dinners",
        "context": {"page": "planner"},
    }
    assert f'id="callie-turn-{run.pk}"' in html
    assert reverse("ai:chat_turn", args=[run.pk]) in html
    assert 'hx-trigger="every 1s"' in html
    assert "Getting started" in html
    # The hello goes away once there's a message.
    assert 'id="callie-empty" hx-swap-oob="delete"' in html


@pytest.mark.django_db
def test_a_finished_turn_shows_steps_and_reply_and_stops_polling(owner_client, home):
    run = finish(turn(home))
    response = owner_client.get(reverse("ai:chat_turn", args=[run.pk]))
    html = response.content.decode()
    assert "Checked this week&#x27;s usage" in html
    assert "Done." in html
    assert "every 1s" not in html
    # A read-only turn changes nothing on the page but still spent budget: usage refreshes.
    assert json.loads(response["HX-Trigger"]) == {"callie:changed": {"changed": ["usage"]}}


@pytest.mark.django_db
def test_a_turn_that_changed_things_lists_them_and_tells_the_page(owner_client, home):
    run = finish(turn(home))
    run.tool_calls = [
        {"tool": "read_plan", "summary": "Read this week's plan"},
        {"tool": "swap", "summary": "Swapped Tue and Thu dinners", "changed": ["plan"]},
    ]
    run.save(update_fields=["tool_calls"])
    response = owner_client.get(reverse("ai:chat_turn", args=[run.pk]))
    html = response.content.decode()
    assert "What changed" in html
    assert "1 change<" in html
    assert html.count("chat-change ") == 1
    assert json.loads(response["HX-Trigger"]) == {"callie:changed": {"changed": ["plan", "usage"]}}


@pytest.mark.django_db
def test_the_thread_lists_turns_oldest_first(owner_client, home):
    first = finish(turn(home, "First"))
    second = turn(home, "Second")
    html = owner_client.get(reverse("ai:chat_thread")).content.decode()
    assert html.index(f"callie-turn-{first.pk}") < html.index(f"callie-turn-{second.pk}")
    assert "Hi, I'm Callie." not in html


@pytest.mark.django_db
def test_user_and_model_text_is_escaped(owner_client, home):
    run = turn(home, "<script>alert(1)</script>")
    GenerationRun.objects.filter(pk=run.pk).update(
        state=RunState.DONE, reply="<img src=x onerror=alert(1)>"
    )
    html = owner_client.get(reverse("ai:chat_thread")).content.decode()
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<img src=x" not in html


@pytest.mark.django_db
def test_confirm_card_answers_yes_or_no(owner_client, home):
    run = finish(turn(home, "confirm-test"))
    assert run.state == RunState.WAITING
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Needs your OK" in html
    assert "Run the confirm test step?" in html
    assert "Waiting for your OK" in html
    assert "every 1s" not in html

    response = owner_client.post(reverse("ai:chat_answer", args=[run.pk]), {"approve": "yes"})
    run.refresh_from_db()
    assert run.state == RunState.QUEUED
    assert run.pending_confirmation["approved"] is True
    assert "every 1s" in response.content.decode()
    run = finish(run)
    html = owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    assert "Ran the confirm test step" in html
    assert "Needs your OK" not in html


@pytest.mark.django_db
def test_cancel_on_the_confirm_card_says_no(owner_client, home):
    run = finish(turn(home, "confirm-test"))
    owner_client.post(reverse("ai:chat_answer", args=[run.pk]), {"approve": "no"})
    run.refresh_from_db()
    assert run.pending_confirmation["approved"] is False
    run = finish(run)
    assert (
        "Okay, I left it as it is."
        in owner_client.get(reverse("ai:chat_turn", args=[run.pk])).content.decode()
    )


@pytest.mark.django_db
def test_answering_a_turn_that_isnt_waiting_just_shows_it(owner_client, home):
    run = finish(turn(home))
    response = owner_client.post(reverse("ai:chat_answer", args=[run.pk]), {"approve": "yes"})
    assert response.status_code == 200
    assert "Done." in response.content.decode()


@pytest.mark.django_db
def test_a_refused_confirm_keeps_the_turn_and_its_card(owner_client, home):
    waiting = finish(turn(home, "confirm-test"))
    # A plan build holds the household's one AI slot.
    GenerationRun.objects.create(
        household=home, kind=RunKind.NEW_PLAN, state=RunState.RUNNING, week_start=week_start(home)
    )
    response = owner_client.post(
        reverse("ai:chat_answer", args=[waiting.pk]), {"approve": "yes"}, HTTP_HX_REQUEST="true"
    )
    html = response.content.decode()
    waiting.refresh_from_db()
    assert waiting.state == RunState.WAITING
    # The swap target is the turn, so the reply must be the whole turn again.
    assert f'id="callie-turn-{waiting.pk}"' in html
    assert "confirm-test" in html
    assert "Needs your OK" in html
    assert 'value="yes"' in html
    assert "Callie is already working on a request" in html
    assert "It frees up when that one finishes." in html


@pytest.mark.django_db
def test_a_limit_shows_under_the_message(owner_client, home):
    send(owner_client, "First")
    response = send(owner_client, "Second")
    html = response.content.decode()
    assert response.status_code == 200
    assert "Second" in html
    assert "Callie is already working on a request" in html
    assert "It frees up when that one finishes." in html
    assert GenerationRun.objects.filter(household=home).count() == 1


@pytest.mark.django_db
def test_an_empty_message_is_refused(owner_client, home):
    html = send(owner_client, "   ").content.decode()
    assert "Type a message for Callie." in html
    assert not GenerationRun.objects.filter(household=home).exists()


@pytest.mark.django_db
def test_another_households_turn_is_404(owner_client, home):
    theirs = turn(make_household("other"), "confirm-test")
    assert owner_client.get(reverse("ai:chat_turn", args=[theirs.pk])).status_code == 404
    answer = owner_client.post(reverse("ai:chat_answer", args=[theirs.pk]), {"approve": "yes"})
    assert answer.status_code == 404


@pytest.mark.django_db
def test_chat_views_need_login(client, home):
    run = turn(home)
    assert client.get(reverse("ai:chat_thread")).status_code == 302
    assert client.post(reverse("ai:chat_send"), {"text": "hi"}).status_code == 302
    assert client.get(reverse("ai:chat_turn", args=[run.pk])).status_code == 302
    assert client.post(reverse("ai:chat_answer", args=[run.pk])).status_code == 302


@pytest.mark.django_db
def test_an_expired_login_sends_the_whole_page_to_login(client, home):
    run = turn(home)
    response = client.get(
        reverse("ai:chat_turn", args=[run.pk]),
        HTTP_HX_REQUEST="true",
        HTTP_HX_CURRENT_URL="http://testserver/shopping/",
    )
    assert response.status_code == 200
    assert response["HX-Redirect"] == f"{reverse('account_login')}?next=/shopping/"
    assert b"<form" not in response.content


# The panel on pages


@pytest.mark.django_db
def test_every_signed_in_page_has_the_panel_and_dock(owner_client):
    for name in ["planning:planner", "planning:shopping", "catalog:recipes"]:
        html = owner_client.get(reverse(name)).content.decode()
        assert 'id="callie"' in html, name
        assert "data-callie-dock" in html, name
        assert "js/callie.js" in html, name


@pytest.mark.django_db
def test_signed_out_pages_have_no_panel(client):
    html = client.get("/").content.decode()
    assert 'id="callie"' not in html


@pytest.mark.django_db
def test_the_chip_names_the_page(owner_client):
    html = owner_client.get(reverse("planning:planner")).content.decode()
    assert 'data-section="planner"' in html
    assert 'class="chat-chip__label">Planner<' in html


@pytest.mark.django_db
def test_a_recipe_page_sends_its_recipe(owner_client, home, rule):  # noqa: F811
    recipe, _ = make_recipe("soba", rule, owner=home, title="Sesame soba & greens")
    html = owner_client.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    assert "Recipe · Sesame soba &amp; greens</span>" in html
    data = html.split('id="callie-context" type="application/json">')[1].split("</script>")[0]
    assert json.loads(data)["recipe"] == recipe.pk


@pytest.mark.django_db
def test_the_callie_page_opens_the_panel_with_the_question(owner_client):
    html = owner_client.get(reverse("ai:callie"), {"q": "Swap <b>dinners</b>"}).content.decode()
    assert 'class="callie is-open"' in html
    assert 'data-ask="Swap &lt;b&gt;dinners&lt;/b&gt;"' in html
    assert "data-callie-dock" not in html
    # Closing it leaves for the Planner when there's no app page to go back to.
    assert f'data-leave="{reverse("planning:planner")}"' in html
