"""The free trial (#209, #224): one AI plan and 15 chat turns for the life of a household, counted
on the server; demo households keep the weekly limits. Nothing reaches a model provider."""

import datetime
import json
from decimal import Decimal
from io import StringIO

import pytest
from allauth.account.models import EmailAddress
from django.core.management import CommandError, call_command
from django.urls import reverse
from procrastinate.contrib.django.models import ProcrastinateJob

from accounts.models import AIPlan
from ai.limits import (
    TRIAL_PLANS,
    TRIAL_TURN_LIMIT,
    TRIAL_TURNS,
    WEEKLY_BUDGET,
    WEEKLY_PLANS,
    LimitReached,
    plans_used_this_week,
    trial_left,
    trial_plans_used,
    trial_turns_used,
)
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import start_run
from ai.turns import confirm_turn, conversation_for, start_turn

from .conftest import make_household
from .test_chat_states import onboarded
from .test_runs import race

pytestmark = pytest.mark.trial

REQUEST = PlanRequest(days=3, meals=["dinner"])


def done(run, state=RunState.READY, requests=1, **fields):
    """End a run as the worker would, freeing the household's AI slot."""
    GenerationRun.objects.filter(pk=run.pk).update(state=state, requests=requests, **fields)
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")
    run.refresh_from_db()
    return run


def chat(household, text="What's for dinner?"):
    return start_turn(conversation_for(household), text)


def demo(household):
    household.ai_plan = AIPlan.DEMO
    household.save(update_fields=["ai_plan"])
    return household


def old_run(household, kind, *, state, requests=1, days_ago=30, **fields):
    """A run from before the trial existed, in an earlier week."""
    created = datetime.date.today() - datetime.timedelta(days=days_ago)
    return GenerationRun.objects.create(
        household=household,
        kind=kind,
        state=state,
        requests=requests,
        week_start=created - datetime.timedelta(days=created.weekday()),
        waits_for_slot=True,
        **fields,
    )


@pytest.mark.django_db
def test_a_new_household_is_on_the_trial_with_one_plan_and_15_messages(home):
    assert home.ai_plan == AIPlan.TRIAL
    assert TRIAL_TURN_LIMIT == 15
    trial = trial_left(home)
    assert (trial.plans_left, trial.turns_left) == (1, 15)
    assert trial.summary == "1 plan and 15 messages left in your free trial"


@pytest.mark.django_db
def test_the_trial_allows_exactly_one_plan(home):
    done(start_run(home, RunKind.NEW_PLAN, REQUEST, actor=home.owner))
    with pytest.raises(LimitReached) as refused:
        start_run(home, RunKind.NEW_PLAN, REQUEST, actor=home.owner)
    assert refused.value.limit == TRIAL_PLANS
    assert refused.value.message == "You've used your free plan. You can still plan by hand."
    with pytest.raises(LimitReached) as rotation:  # Rotation drafts use the same plan.
        start_run(home, RunKind.ROTATION, REQUEST, wait=True)
    assert rotation.value.limit == TRIAL_PLANS
    assert trial_left(home).plans_left == 0


@pytest.mark.django_db
def test_the_trial_allows_exactly_15_chat_turns(home):
    for _ in range(15):
        done(chat(home), state=RunState.DONE)
    with pytest.raises(LimitReached) as refused:
        chat(home)
    assert refused.value.limit == TRIAL_TURNS
    assert trial_left(home).turns_left == 0
    assert GenerationRun.objects.filter(kind=RunKind.AGENT_TURN).count() == 15


@pytest.mark.django_db
def test_a_household_that_used_3_messages_has_12_left(home):
    """The old trial was 3 messages. Counting is lifetime, so the raise gives 12 more."""
    for _ in range(3):
        old_run(home, RunKind.AGENT_TURN, state=RunState.DONE)
    assert trial_left(home).turns_left == 12
    for _ in range(12):
        done(chat(home), state=RunState.DONE)
    with pytest.raises(LimitReached) as refused:
        chat(home)
    assert refused.value.limit == TRIAL_TURNS
    assert trial_turns_used(home) == 15


@pytest.mark.django_db
def test_a_plan_counts_from_its_start_unless_it_never_reached_the_model(home):
    failed = start_run(home, RunKind.NEW_PLAN, REQUEST)
    done(failed, state=RunState.FAILED, requests=0)
    assert trial_plans_used(home) == 0  # Failed before any model request: given back.
    cancelled = start_run(home, RunKind.NEW_PLAN, REQUEST)
    done(cancelled, state=RunState.CANCELLED, requests=0)
    assert trial_plans_used(home) == 0  # Cancelled before Callie started.
    running = start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert trial_plans_used(home) == 1  # Counts while it runs, so a second can't start.
    done(running, state=RunState.DISCARDED)
    assert trial_plans_used(home) == 1  # Throwing the draft away doesn't give it back.


@pytest.mark.django_db
def test_a_plan_that_failed_after_the_model_counts_but_gets_one_free_retry(home):
    failed = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    assert trial_plans_used(home) == 1  # The model was paid for.
    with pytest.raises(LimitReached) as refused:  # A new run is refused...
        start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert refused.value.limit == TRIAL_PLANS
    retry = start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)  # ...its Retry isn't.
    assert retry.draft_meta == {"free_retry_of": failed.pk}
    assert trial_plans_used(home) == 1  # The failed run and its retry share one plan.
    done(retry, state=RunState.FAILED, requests=2)
    with pytest.raises(LimitReached):  # A failed retry gets no free retry of its own.
        start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=retry)
    with pytest.raises(LimitReached):  # And the first failure's free retry is spent.
        start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)
    assert trial_plans_used(home) == 1


@pytest.mark.django_db
def test_repeated_failing_runs_cant_loop_on_the_trial(home):
    first = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    done(
        start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=first),
        state=RunState.FAILED,
        requests=3,
    )
    for _ in range(3):
        with pytest.raises(LimitReached) as refused:
            start_run(home, RunKind.NEW_PLAN, REQUEST)
        assert refused.value.limit == TRIAL_PLANS
    assert GenerationRun.objects.count() == 2


@pytest.mark.django_db
def test_the_free_retry_survives_a_finished_draft(home):
    """The generation writes its draft's recipes into `draft_meta`; the retry mark stays."""
    failed = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    retry = start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)
    done(retry, draft_meta={"free_retry_of": failed.pk, "recipes": [], "ingredients": []})
    assert trial_plans_used(home) == 1


@pytest.mark.django_db
def test_retry_on_the_generate_page_is_free_once(client, home):
    client.force_login(home.owner)
    failed = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    response = client.post(reverse("planning:generate_retry", args=[failed.pk]))
    assert response.status_code == 302
    retry = GenerationRun.objects.exclude(pk=failed.pk).get()
    assert retry.draft_meta == {"free_retry_of": failed.pk}
    queued = client.get(reverse("planning:generate_run", args=[retry.pk]))
    note = 'class="generating__note is-hidden" id="generate-cancel-note"'
    assert note in queued.text  # Cancel while queued gives the plan back, so it says nothing.
    # Running, before any request is saved: `requests` is only written when the run ends.
    GenerationRun.objects.filter(pk=retry.pk).update(state=RunState.RUNNING, requests=0)
    poll = client.get(reverse("planning:generate_status", args=[retry.pk]))
    assert 'class="generating__note" id="generate-cancel-note" hx-swap-oob="true"' in poll.text
    running = client.get(reverse("planning:generate_run", args=[retry.pk]))
    assert 'class="generating__note" id="generate-cancel-note">' in running.text
    assert "Cancelling still uses your free plan." in running.text


@pytest.mark.django_db
def test_cancelling_the_queued_free_retry_doesnt_free_a_new_run(client, home):
    """The reviewer's loop: fail after the model, Try again, cancel the queued retry, start new."""
    client.force_login(home.owner)
    failed = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    client.post(reverse("planning:generate_retry", args=[failed.pk]))
    retry = GenerationRun.objects.exclude(pk=failed.pk).get()
    client.post(reverse("planning:generate_cancel", args=[retry.pk]))
    retry.refresh_from_db()
    assert (retry.state, retry.requests) == (RunState.CANCELLED, 0)
    assert trial_plans_used(home) == 1
    with pytest.raises(LimitReached) as refused:
        start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert refused.value.limit == TRIAL_PLANS
    # The retry never reached the model, so Try again on the failure is still free once.
    again = start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)
    done(again, state=RunState.FAILED, requests=1)
    assert trial_plans_used(home) == 1
    with pytest.raises(LimitReached):
        start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)


@pytest.mark.django_db
def test_a_free_retry_that_fails_before_the_model_frees_nothing(home):
    failed = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    retry = start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)
    done(retry, state=RunState.FAILED, requests=0)
    assert trial_plans_used(home) == 1
    with pytest.raises(LimitReached):
        start_run(home, RunKind.NEW_PLAN, REQUEST)


@pytest.mark.django_db
def test_old_failed_runs_get_no_free_retry_once_the_trial_plan_is_used(home):
    old_run(home, RunKind.NEW_PLAN, state=RunState.ACCEPTED, days_ago=40)
    failures = [
        old_run(home, RunKind.NEW_PLAN, state=RunState.FAILED, days_ago=days)
        for days in (30, 20, 10)
    ]
    for failure in failures:
        with pytest.raises(LimitReached) as refused:
            start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failure)
        assert refused.value.limit == TRIAL_PLANS
    assert GenerationRun.objects.count() == 4


@pytest.mark.django_db
def test_a_demo_households_retry_follows_the_weekly_rule(home):
    demo(home)
    failed = done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.FAILED, requests=3)
    retry = start_run(home, RunKind.NEW_PLAN, REQUEST, retry_of=failed)
    assert retry.draft_meta == {}  # No trial retry mark; the weekly count sees two plans.
    assert plans_used_this_week(home) == 2


@pytest.mark.django_db
def test_cancelling_after_callie_started_uses_the_plan(home):
    done(start_run(home, RunKind.NEW_PLAN, REQUEST), state=RunState.CANCELLED, requests=2)
    assert trial_plans_used(home) == 1


@pytest.mark.django_db
def test_existing_households_count_what_they_already_used(home, other):
    old_run(home, RunKind.NEW_PLAN, state=RunState.ACCEPTED)
    for _ in range(2):
        old_run(home, RunKind.AGENT_TURN, state=RunState.DONE)
    trial = trial_left(home)
    assert (trial.plans_left, trial.turns_left) == (0, TRIAL_TURN_LIMIT - 2)
    with pytest.raises(LimitReached) as refused:
        start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert refused.value.limit == TRIAL_PLANS
    for _ in range(TRIAL_TURN_LIMIT + 2):
        old_run(other, RunKind.AGENT_TURN, state=RunState.DONE)
    with pytest.raises(LimitReached) as over:
        chat(other)
    assert over.value.limit == TRIAL_TURNS
    assert trial_left(other).turns_left == 0


@pytest.mark.django_db
def test_a_rework_or_confirmation_inside_a_turn_counts_once(home):
    run = chat(home, "confirm-test")
    ProcrastinateJob.objects.filter(pk=run.job_id).update(status="succeeded")
    pending = {
        "calls": [{"id": "c1", "tool": "confirm_test", "arguments": {}, "question": "Go?"}],
        "messages": [],
    }
    GenerationRun.objects.filter(pk=run.pk).update(
        state=RunState.WAITING, pending_confirmation=pending, requests=2
    )
    # A rework the turn ran (ai.build_tools.rework_plan) is a nested run with a source.
    for source in ("rework", "built"):
        old_run(
            home, RunKind.NEW_PLAN, state=RunState.READY, days_ago=0, draft_meta={"source": source}
        )
    run.refresh_from_db()
    confirm_turn(run, approve=True)  # Going on after Confirm is the same turn.
    assert trial_turns_used(home) == 1
    assert trial_plans_used(home) == 0


@pytest.mark.django_db
def test_a_turn_that_never_reached_the_model_gives_its_message_back(home):
    done(chat(home), state=RunState.FAILED, requests=0)
    done(chat(home), state=RunState.CANCELLED, requests=0)
    assert trial_turns_used(home) == 0
    done(chat(home), state=RunState.FAILED, requests=1)
    assert trial_turns_used(home) == 1


@pytest.mark.django_db(transaction=True)
def test_two_starts_at_once_cant_both_take_the_last_plan(home):
    runs, refusals = race(3, lambda: start_run(home, RunKind.ROTATION, REQUEST, wait=True))
    assert len(runs) == 1
    assert refusals == [TRIAL_PLANS] * 2


@pytest.mark.django_db(transaction=True)
def test_two_messages_at_once_cant_both_take_the_last_turn(home):
    for _ in range(TRIAL_TURN_LIMIT - 1):
        old_run(home, RunKind.AGENT_TURN, state=RunState.DONE)
    conversation_for(home)
    runs, refusals = race(3, lambda: chat(home))
    assert len(runs) == 1
    # The losers hit the trial or the one-job slot; neither starts a turn.
    assert set(refusals) <= {TRIAL_TURNS, "one_job"}
    assert trial_turns_used(home) == TRIAL_TURN_LIMIT


@pytest.mark.django_db
def test_a_demo_household_skips_the_trial_but_keeps_the_weekly_limits(home, settings):
    demo(home)
    assert trial_left(home) is None
    for _ in range(settings.AI_PLANS_PER_WEEK):
        done(start_run(home, RunKind.NEW_PLAN, REQUEST))
    with pytest.raises(LimitReached) as plans:
        start_run(home, RunKind.NEW_PLAN, REQUEST)
    assert plans.value.limit == WEEKLY_PLANS
    for _ in range(4):
        done(chat(home), state=RunState.DONE)
    GenerationRun.objects.filter(kind=RunKind.AGENT_TURN).update(cost=Decimal("0.50"))
    with pytest.raises(LimitReached) as budget:
        chat(home)
    assert budget.value.limit == WEEKLY_BUDGET


@pytest.mark.django_db
def test_the_generate_page_shows_the_trial_and_the_used_up_message(client, home):
    client.force_login(home.owner)
    page = client.get(reverse("planning:generate"))
    assert "Uses your free plan. 1 plan and 15 messages left in your free trial." in page.text
    done(start_run(home, RunKind.NEW_PLAN, REQUEST))
    used = client.get(reverse("planning:generate"))
    assert "You've used your free plan" in used.text
    assert "You can still plan by hand" in used.text
    refused = client.post(reverse("planning:generate"), {})
    assert GenerationRun.objects.count() == 1
    assert refused.status_code in (400, 429)


@pytest.mark.django_db
def test_the_callie_panel_shows_whats_left_and_refuses_a_sixteenth_message(client, home):
    client.force_login(home.owner)
    thread = client.get(reverse("ai:chat_thread"))
    assert "1 plan and 15 messages left in your free trial." in thread.text
    sent = client.post(reverse("ai:chat_send"), {"text": "Hi"})
    assert "1 plan and 14 messages left in your free trial." in sent.text
    assert 'hx-swap-oob="true"' in sent.text
    done(GenerationRun.objects.get(), state=RunState.DONE)
    for _ in range(14):
        done(chat(home), state=RunState.DONE)
    refused = client.post(reverse("ai:chat_send"), {"text": "One more"})
    assert "You&#x27;ve used your free messages" in refused.text
    assert "You can still plan by hand" in refused.text
    assert GenerationRun.objects.filter(kind=RunKind.AGENT_TURN).count() == 15


@pytest.mark.django_db
def test_a_demo_household_sees_no_trial_line(client, home):
    demo(home)
    client.force_login(home.owner)
    assert "free trial" not in client.get(reverse("ai:chat_thread")).text
    assert "free trial" not in client.get(reverse("planning:generate")).text


# grant_demo_ai


def verified(household, email, verified=True):
    EmailAddress.objects.create(user=household.owner, email=email, primary=True, verified=verified)


@pytest.mark.django_db
def test_grant_demo_ai_by_verified_email_and_revoke_by_id(home):
    verified(home, "cook@example.com")
    out = StringIO()
    call_command("grant_demo_ai", "--email", "Cook@Example.com", stdout=out)
    home.refresh_from_db()
    assert home.ai_plan == AIPlan.DEMO
    assert "cook@example.com" not in out.getvalue()  # Logs name IDs only.
    call_command("grant_demo_ai", "--user-id", str(home.owner_id), "--revoke", stdout=StringIO())
    home.refresh_from_db()
    assert home.ai_plan == AIPlan.TRIAL


@pytest.mark.django_db
def test_grant_demo_ai_refuses_an_unverified_or_unknown_email(home, other):
    verified(home, "cook@example.com", verified=False)
    with pytest.raises(CommandError, match="No user has verified"):
        call_command("grant_demo_ai", "--email", "cook@example.com")
    with pytest.raises(CommandError, match="No user has verified"):
        call_command("grant_demo_ai", "--email", "nobody@example.com")
    with pytest.raises(CommandError, match="No user with ID"):
        call_command("grant_demo_ai", "--user-id", "999999")
    home.refresh_from_db()
    assert home.ai_plan == AIPlan.TRIAL


@pytest.mark.django_db
def test_a_new_signup_after_a_demo_grant_is_still_on_the_trial(home):
    demo(home)
    later = make_household("later")
    assert later.ai_plan == AIPlan.TRIAL


@pytest.mark.django_db
def test_settings_shows_the_trial_meters(client, home):
    client.force_login(home.owner)
    done(chat(home), state=RunState.DONE)
    page = client.get(reverse("accounts:settings_plan"))
    assert "Free plan" in page.text and "0 of 1 used" in page.text
    assert "Free messages" in page.text and "1 of 15 used" in page.text
    assert "Plans this week" not in page.text


# Usage stays in sync across the Callie panel and Settings (#224)


def changed(response):
    return json.loads(response["HX-Trigger"])["callie:changed"]["changed"]


@pytest.fixture
def cook(client):
    """A signed-in owner with a finished onboarding, as Settings needs, on the free trial."""
    user = onboarded()
    client.force_login(user)
    return user.household


def settings_views(client):
    """Settings overview and Settings Plan, as the panel's refresh fetches them."""
    names = ("accounts:settings", "accounts:settings_plan")
    return [client.get(reverse(name), HTTP_X_CALLIE_REFRESH="1").text for name in names]


@pytest.mark.django_db
def test_after_each_send_chat_and_both_settings_views_agree(client, cook):
    for page in settings_views(client):
        assert 'data-callie-refresh="usage"' in page
        assert "0 of 15 used" in page

    sent = client.post(reverse("ai:chat_send"), {"text": "Hi"}, HTTP_HX_REQUEST="true")
    assert changed(sent) == ["usage"]
    assert "1 plan and 14 messages left in your free trial." in sent.text
    for page in settings_views(client):
        assert "1 of 15 used" in page

    # The turn ends: the page hears it even with nothing else changed, and the line re-counts.
    run = done(GenerationRun.objects.get(), state=RunState.DONE)
    finished = client.get(reverse("ai:chat_turn", args=[run.pk]), HTTP_HX_REQUEST="true")
    assert changed(finished) == ["usage"]
    assert 'id="callie-trial" hx-swap-oob="true"' in finished.text
    assert "1 plan and 14 messages left in your free trial." in finished.text

    # A message that ends before its first model request is given back everywhere.
    second = client.post(reverse("ai:chat_send"), {"text": "Again"}, HTTP_HX_REQUEST="true")
    assert "1 plan and 13 messages left in your free trial." in second.text
    run = done(GenerationRun.objects.latest("pk"), state=RunState.FAILED, requests=0)
    refunded = client.get(reverse("ai:chat_turn", args=[run.pk]), HTTP_HX_REQUEST="true")
    assert "usage" in changed(refunded)
    assert "1 plan and 14 messages left in your free trial." in refunded.text
    for page in settings_views(client):
        assert "1 of 15 used" in page


@pytest.mark.django_db
def test_a_running_turn_doesnt_ask_the_page_to_refresh(client, home):
    client.force_login(home.owner)
    run = chat(home)
    polled = client.get(reverse("ai:chat_turn", args=[run.pk]), HTTP_HX_REQUEST="true")
    assert "HX-Trigger" not in polled
    assert "callie-trial" not in polled.text


@pytest.mark.django_db
def test_a_demo_households_meters_refresh_too(client, cook):
    demo(cook)
    sent = client.post(reverse("ai:chat_send"), {"text": "Hi"}, HTTP_HX_REQUEST="true")
    assert changed(sent) == ["usage"]
    assert "free trial" not in sent.text
    for page in settings_views(client):
        assert 'data-callie-refresh="usage"' in page
        assert "Callie this week" in page
