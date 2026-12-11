"""The household's plan run in the shell and inline (#223).

Runs use `AI_MODEL=test` and run in the test by calling `execute_run`, as the worker would. "Now"
is Monday Dec 14, 2026 in Los Angeles, like the rotation tests.
"""

import datetime
from html import unescape
from unittest import mock

import pytest
from django.db import connection
from django.test import Client
from django.urls import reverse
from procrastinate.contrib.django.models import ProcrastinateJob

from accounts.models import Membership, Role
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import cancel_run, start_run
from ai.scripted import FAIL_PROMPT
from ai.work import execute_run
from planning.models import MealPlan, ShoppingItem
from rotation.services.placement import place_rotation_weeks
from tests.ai.conftest import make_household
from tests.rotation import test_placement
from tests.rotation.test_placement import MONDAY_LA, STARTED, rotate

sp = test_placement.sp

pytestmark = pytest.mark.django_db

POLLER = 'hx-trigger="every 3s, '


@pytest.fixture(autouse=True)
def now():
    with mock.patch("django.utils.timezone.now", return_value=MONDAY_LA):
        yield


@pytest.fixture(autouse=True)
def empty_queue():
    """procrastinate's tables aren't managed by Django, so clear the jobs a test deferred."""
    yield
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


@pytest.fixture
def owner(sp, client):
    client.force_login(sp.household.owner)
    return client


def page(client, name, *args, query=""):
    response = client.get(reverse(name, args=args) + query)
    assert response.status_code == 200
    return unescape(response.content.decode())


def started(sp, prompt="Lots of soup"):
    request = PlanRequest(days=3, meals=["dinner"], cook_days=[0], prompt=prompt)
    return start_run(sp.household, RunKind.NEW_PLAN, request, actor=sp.household.owner)


def ran(run):
    """Run it as the worker would, then drop its queued job, which the worker would finish."""
    execute_run(run.pk)
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [run.job_id])
    run.refresh_from_db()
    return run


def pill(html):
    """The shell's status, from its wrapper to the end of the toast stack."""
    start = html.index('id="run-status"')
    return html[start : html.index("</body>", start)]


def banner(html):
    start = html.index('id="run-banner"')
    return html[start : start + 2500]


# ---------- In flight ----------


def test_a_plan_in_flight_shows_in_the_shell_with_a_link_back(sp, owner):
    run = started(sp)
    progress = reverse("planning:generate_run", args=[run.pk])

    html = page(owner, "catalog:recipes")

    shell = pill(html)
    assert "Making your plan..." in shell
    assert f'href="{progress}"' in shell
    assert html.count(POLLER) == 1
    assert f"run={run.pk}&phase=working" in html


def test_only_this_runs_chat_card_hides_the_pill(sp, owner):
    """An older run's chat card must not hide the pill for a newer run (#227 review)."""
    run = started(sp)

    shell = pill(page(owner, "catalog:recipes"))

    assert f"#chat-run-{run.pk} .run-banner) .run-pill" in shell
    assert ".chat-run .run-banner) .run-pill" not in shell


def test_the_planner_and_saved_plans_show_it_inline_with_one_poller(sp, owner):
    run = started(sp)
    progress = reverse("planning:generate_run", args=[run.pk])

    for name in ("planning:planner", "planning:saved_plans"):
        html = page(owner, name)
        inline = banner(html)
        assert "Making your plan..." in inline
        assert "View progress" in inline
        assert f'href="{progress}"' in inline
        assert "run-pill" not in pill(html)  # the banner says it; the pill only polls
        assert html.count(POLLER) == 1


def test_no_meals_or_groceries_before_the_plan_is_placed(sp, owner):
    plans, items = MealPlan.objects.count(), ShoppingItem.objects.count()
    run = ran(started(sp))
    assert run.state == RunState.READY

    page(owner, "planning:planner")
    page(owner, "planning:shopping")

    assert MealPlan.objects.count() == plans
    assert ShoppingItem.objects.count() == items


def test_the_runs_own_pages_leave_the_shell_status_off(sp, owner):
    run = started(sp)
    assert 'id="run-status"' not in page(owner, "planning:generate_run", run.pk)
    ran(run)
    assert 'id="run-status"' not in page(owner, "planning:generate_run", run.pk)


# ---------- Polling ----------


def test_the_poll_answers_204_until_something_changes(sp, owner):
    run = started(sp)
    url = reverse("planning:run_current")

    same = owner.get(url, {"surface": "planner", "run": run.pk, "phase": "working"})
    assert same.status_code == 204

    ran(run)
    response = owner.get(
        url,
        {"surface": "planner", "run": run.pk, "phase": "working"},
        headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/planner/"},
    )
    html = unescape(response.content.decode())
    assert response.status_code == 200
    assert POLLER not in html  # nothing in flight: polling stops
    assert 'hx-swap-oob="true"' in html
    assert "Review plan" in html


def test_a_poll_with_nothing_to_show_swaps_nothing(sp, owner):
    assert owner.get(reverse("planning:run_current")).status_code == 204


# ---------- Ready ----------


def test_a_reload_picks_it_back_up_and_ready_reads_review_plan(sp, owner):
    run = started(sp)
    assert "Making your plan..." in page(owner, "planning:planner")

    ran(run)
    review = reverse("planning:generate_run", args=[run.pk])

    html = page(owner, "planning:planner")
    assert "Your new plan is ready" in banner(html)
    assert f'href="{review}"' in banner(html)
    assert "Review plan" in banner(html)
    assert POLLER not in html

    html = page(owner, "catalog:recipes")
    assert "Plan ready" in pill(html)
    assert "Review plan" in pill(html)
    assert f'href="{review}"' in pill(html)


def test_saving_the_draft_clears_the_status(sp, owner):
    run = ran(started(sp))
    owner.post(reverse("planning:generate_save", args=[run.pk]))

    html = page(owner, "planning:planner")
    assert "run-pill" not in pill(html)
    assert "Review plan" not in banner(html)


# ---------- Failed or cancelled ----------


def test_a_failed_plan_offers_retry_and_dismiss(sp, owner):
    run = ran(started(sp, FAIL_PROMPT))
    assert run.state == RunState.FAILED
    retry = reverse("planning:generate_retry", args=[run.pk])
    dismiss = reverse("planning:run_dismiss", args=[run.pk])

    html = page(owner, "planning:planner")
    inline = banner(html)
    assert "Callie is unavailable right now" in inline
    assert f'action="{retry}"' in inline
    assert f'action="{dismiss}"' in inline
    assert POLLER not in html

    shell = pill(page(owner, "catalog:recipes"))
    assert "Plan failed" in shell
    assert "Retry" in shell
    assert "Dismiss" in shell

    response = owner.post(retry)
    retried = GenerationRun.objects.exclude(pk=run.pk).get()
    assert response.url == reverse("planning:generate_run", args=[retried.pk])
    assert "Making your plan..." in page(owner, "planning:planner")


def test_dismiss_hides_a_failure_for_this_session(sp, owner):
    run = ran(started(sp, FAIL_PROMPT))
    dismiss = reverse("planning:run_dismiss", args=[run.pk])

    response = owner.post(
        dismiss,
        {"surface": "planner"},
        headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/planner/"},
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert "run-pill" not in html
    assert 'hx-swap-oob="true"' in html
    assert "is unavailable" not in html

    assert "is unavailable" not in page(owner, "planning:planner")
    assert GenerationRun.objects.get(pk=run.pk).state == RunState.FAILED  # the run is untouched

    response = owner.post(dismiss, {"next": "https://example.com/"})
    assert response.url == reverse("planning:planner")


def test_a_cancelled_plan_offers_retry(sp, owner):
    run = cancel_run(started(sp))
    assert run.state == RunState.CANCELLED

    inline = banner(page(owner, "planning:planner"))
    assert "Plan cancelled" in inline
    assert reverse("planning:generate_retry", args=[run.pk]) in inline


def test_a_failure_from_days_ago_drops_off(sp, owner):
    run = ran(started(sp, FAIL_PROMPT))
    GenerationRun.objects.filter(pk=run.pk).update(
        finished_at=MONDAY_LA - datetime.timedelta(days=2)
    )
    assert "is unavailable" not in page(owner, "planning:planner")


# ---------- Who sees it ----------


def test_a_child_sees_no_run(sp, owner):
    run = started(sp)
    child = make_household("kit").owner
    Membership.objects.create(user=child, household=sp.household, role=Role.CHILD)
    client = Client()
    client.force_login(child)

    html = page(client, "planning:planner")
    assert "Making your plan" not in html
    assert POLLER not in html
    response = client.get(reverse("planning:run_current"), {"chat_run": f"{run.pk}:"})
    assert response.status_code == 204


def test_another_household_sees_nothing_and_cant_dismiss(sp, owner):
    run = ran(started(sp, FAIL_PROMPT))
    stranger = Client()
    stranger.force_login(make_household("other").owner)

    response = stranger.get(reverse("planning:run_current"))
    assert "is unavailable" not in response.content.decode()
    assert stranger.post(reverse("planning:run_dismiss", args=[run.pk])).status_code == 404


# ---------- Rotation drafts ----------


def test_a_rotation_draft_shows_on_rotation_and_reads_review_plan_when_ready(sp, owner):
    rotate(sp, "Easy dinners")
    [week] = place_rotation_weeks(MONDAY_LA)
    label = "Dec 21–27"

    html = page(owner, "rotation:rotation")
    assert f"Drafting {label}..." in banner(html)
    assert "Callie is drafting it" in html
    assert html.count(POLLER) == 1
    assert f"Drafting {label}..." in pill(page(owner, "catalog:recipes"))
    assert "Drafting" not in banner(page(owner, "planning:saved_plans"))  # not headed there

    execute_run(week.generation_run_id)
    review = reverse("rotation:review", args=[week.pk])
    inline = banner(page(owner, "rotation:rotation"))
    assert f"Your plan for {label} is ready" in inline
    assert f'href="{review}"' in inline
    assert STARTED.isoformat() not in inline  # no Retry while a draft waits


# ---------- Started from the Callie chat ----------


def chat_started(sp, owner):
    """Ask Callie for a plan in the chat, say yes, and let the turn finish."""
    owner.post(
        reverse("ai:chat_send"), {"text": "plan-test", "context": "{}"}, HTTP_HX_REQUEST="true"
    )
    turn = GenerationRun.objects.get(kind=RunKind.AGENT_TURN)
    finished(turn)
    assert turn.state == RunState.WAITING  # generate_plan asks first
    owner.post(reverse("ai:chat_answer", args=[turn.pk]), {"approve": "yes"})
    finished(turn)
    assert turn.state == RunState.DONE
    return turn, GenerationRun.objects.get(kind=RunKind.NEW_PLAN)


def finished(turn):
    execute_run(turn.pk)
    turn.refresh_from_db()
    ProcrastinateJob.objects.filter(pk=turn.job_id).update(status="succeeded")
    return turn


def test_a_plan_started_in_the_chat_shows_everywhere_as_one_run(sp, owner):
    turn, run = chat_started(sp, owner)
    progress = reverse("planning:generate_run", args=[run.pk])

    # The turn shows the run right away, and tells the page so the pill asks once.
    response = owner.get(reverse("ai:chat_turn", args=[turn.pk]), HTTP_HX_REQUEST="true")
    html = unescape(response.content.decode())
    assert "library" in response["HX-Trigger"]
    card = html[html.index(f'id="chat-run-{run.pk}"') :]
    assert "Generating plan..." in card
    assert f'href="{progress}"' in card
    assert f'value="{run.pk}:working"' in card
    assert "every " not in html  # the finished turn and its card don't poll

    # The Planner and Saved plans show the same run in flight.
    for name in ("planning:planner", "planning:saved_plans"):
        html = page(owner, name)
        assert "Making your plan..." in banner(html)
        assert f'href="{progress}"' in banner(html)
        assert html.count(POLLER) == 1

    # A reload and a reopened chat show that same run: no second run, job, or poller.
    thread = page(owner, "ai:chat_thread")
    assert thread.count(f'id="chat-run-{run.pk}"') == 1
    assert "Generating plan..." in thread
    assert "every " not in thread
    assert GenerationRun.objects.filter(kind=RunKind.NEW_PLAN).count() == 1
    assert ProcrastinateJob.objects.filter(args__run_id=run.pk).count() == 1

    # Nothing changed yet: the pill's poll, with the chat card, answers 204.
    poll = {"run": run.pk, "phase": "working", "chat_run": f"{run.pk}:working"}
    assert owner.get(reverse("planning:run_current"), poll).status_code == 204

    # At ready, the poll swaps the pill and the chat card, and every surface reads Review plan.
    ran(run)
    response = owner.get(
        reverse("planning:run_current"),
        poll,
        headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/recipes/"},
    )
    html = unescape(response.content.decode())
    assert response.status_code == 200
    assert "Plan ready" in pill(html + "</body>")
    card = html[html.index(f'id="chat-run-{run.pk}"') :]
    assert 'hx-swap-oob="true"' in card
    assert "Review plan" in card
    assert f'href="{progress}"' in card
    assert POLLER not in html

    for name in ("planning:planner", "planning:saved_plans"):
        assert f'href="{progress}"' in banner(page(owner, name))
        assert "Review plan" in banner(page(owner, name))
    assert "Review plan" in pill(page(owner, "catalog:recipes"))
    thread = page(owner, "ai:chat_thread")
    assert thread.count(f'id="chat-run-{run.pk}"') == 1
    assert "Review plan" in thread
    assert f'href="{progress}"' in thread


def test_the_idle_pill_asks_once_when_a_chat_turn_changes_something(sp, owner):
    html = page(owner, "catalog:recipes")
    shell = pill(html)
    assert 'hx-trigger="callie:changed from:body"' in shell
    assert 'hx-include="[name=chat_run]"' in shell
    assert owner.get(reverse("planning:run_current"), {"run": "", "phase": ""}).status_code == 204


def test_the_chat_card_ignores_another_households_run(sp, owner):
    other = make_household("other")
    request = PlanRequest(days=1, meals=["dinner"])
    theirs = start_run(other, RunKind.NEW_PLAN, request, actor=other.owner)

    response = owner.get(
        reverse("planning:run_current"), {"run": "", "phase": "", "chat_run": f"{theirs.pk}:"}
    )
    assert response.status_code == 204
