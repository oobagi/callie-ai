"""Callie's rotation and account tools (#71). Tools are called directly with a tool context, as
MCP does, and through whole turns on a scripted model. Nothing reaches a provider."""

import datetime
from dataclasses import replace
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from pydantic_ai import ApprovalRequired
from pydantic_ai.messages import ToolCallPart

from accounts.models import Household
from accounts.services import pending_email
from ai import account_tools, rotation_tools
from ai.mcp.server import _kind
from ai.models import GenerationRun, RunState
from ai.tools import CallieDeps, callie_tools
from ai.turns import PasswordNeeded, confirm_turn, turn_status
from ai.work import execute_run
from planning.models import MealPlan, PlanState
from rotation.models import Rotation, RotationEntry, RunResult
from rotation.services.placement import place_rotation_weeks
from rotation.services.weeks import first_week_start, household_today
from tests.helpers import sample_plan

from .conftest import make_household
from .test_plan_tools import call, finish, last_returns, refused, scripted, start

LENTIL_SOUP = 7008
PASSWORD = "plum-kettle-49"
WEEK = datetime.timedelta(weeks=1)


@pytest.fixture(autouse=True)
def clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def sp():
    sp = sample_plan()
    owner = sp.household.owner
    owner.set_password(PASSWORD)
    owner.save()
    return sp


@pytest.fixture
def deps(sp):
    return CallieDeps(household=sp.household, actor=sp.household.owner)


@pytest.fixture
def other():
    other = make_household("other")
    return CallieDeps(household=other, actor=other.owner)


def first_week(sp):
    return first_week_start(household_today(sp.household))


def on_with_a_landed_week(sp, deps):
    """Add the sample saved plan and turn on: its first week lands now. Returns that Monday."""
    call(rotation_tools.add_to_rotation, deps, plan_id=sp.template.pk)
    call(rotation_tools.set_rotation_on, deps, on=True)
    start = first_week(sp)
    assert Rotation.objects.get().runs.get(week_start=start).result == RunResult.PLACED
    return start


# Rotation


@pytest.mark.django_db
def test_add_read_move_and_remove_rows(sp, deps):
    assert call(rotation_tools.read_rotation, deps).data["rows"] == []

    plan_row = call(rotation_tools.add_to_rotation, deps, plan_id=sp.template.pk)
    first = first_week(sp)
    assert plan_row.summary == (
        f"Added Sample week to the rotation for {rotation_tools.week_words(first)}"
    )
    assert plan_row.changed == ["rotation"]
    recipe_row = call(rotation_tools.add_to_rotation, deps, recipe_id=LENTIL_SOUP, slot="lunch")
    callie_row = call(
        rotation_tools.add_to_rotation, deps, callie_prompt="Easy dinners", days=5, meals=["dinner"]
    )

    rotation = call(rotation_tools.read_rotation, deps).data
    assert rotation["is_on"] is False
    rows = rotation["rows"]
    assert [row["entry_id"] for row in rows] == [
        plan_row.data["entry_id"],
        recipe_row.data["entry_id"],
        callie_row.data["entry_id"],
    ]
    assert [row["week_start"] for row in rows] == [(first + WEEK * k).isoformat() for k in range(3)]
    assert rows[0]["plan_id"] == sp.template.pk and rows[0]["name"] == "Sample week"
    assert rows[2]["callie_request"] == {"prompt": "Easy dinners", "days": 5, "meals": ["dinner"]}

    moved = call(
        rotation_tools.move_rotation_row, deps, entry_id=callie_row.data["entry_id"], position=0
    )
    assert moved.data["entry_ids"][0] == callie_row.data["entry_id"]
    assert moved.summary == "Moved New plan from Callie to spot 1 in the rotation"

    removed = call(rotation_tools.remove_from_rotation, deps, entry_id=plan_row.data["entry_id"])
    assert removed.summary == "Removed Sample week from the rotation"
    assert RotationEntry.objects.count() == 2


@pytest.mark.django_db
def test_adding_needs_exactly_one_source(sp, deps):
    assert refused(rotation_tools.add_to_rotation, deps)["error"] == "invalid"
    error = refused(
        rotation_tools.add_to_rotation, deps, plan_id=sp.template.pk, recipe_id=LENTIL_SOUP
    )
    assert error["error"] == "invalid"


@pytest.mark.django_db
def test_rotation_tools_never_reach_another_household(sp, deps, other):
    assert refused(rotation_tools.add_to_rotation, other, plan_id=sp.template.pk) == {
        "error": "not_found",
        "message": "Nothing with that ID in this household.",
    }
    entry_id = call(rotation_tools.add_to_rotation, deps, plan_id=sp.template.pk).data["entry_id"]
    for tool, args in [
        (rotation_tools.remove_from_rotation, {"entry_id": entry_id}),
        (rotation_tools.move_rotation_row, {"entry_id": entry_id, "position": 0}),
    ]:
        assert refused(tool, other, **args)["error"] == "not_found"
    assert refused(rotation_tools.set_rotation_on, other, on=True)["message"] == (
        rotation_tools.NO_ROTATION
    )
    assert call(rotation_tools.read_rotation, other).data["rows"] == []
    assert RotationEntry.objects.filter(pk=entry_id).exists()


@pytest.mark.django_db
def test_turning_on_places_the_due_week_and_off_stops(sp, deps):
    assert refused(rotation_tools.set_rotation_on, deps, on=True)["error"] == "invalid"
    start = on_with_a_landed_week(sp, deps)
    rotation = Rotation.objects.get()
    assert rotation.is_on and rotation.started_on == start
    plan = rotation.runs.get(week_start=start).meal_plan
    assert plan.start_date == start

    off = call(rotation_tools.set_rotation_on, deps, on=False)
    assert off.summary == "Turned the rotation off"
    rotation.refresh_from_db()
    assert not rotation.is_on
    assert MealPlan.objects.get(pk=plan.pk).state != PlanState.REMOVED


@pytest.mark.django_db
def test_skipping_a_week_that_hasnt_landed_acts_now_and_unskip_undoes_it(sp, deps):
    start = on_with_a_landed_week(sp, deps)
    later = start + WEEK

    step = call(rotation_tools.skip_rotation_week, deps, approved=False, week_start=later)
    assert step.summary == f"Skipped {rotation_tools.week_words(later)} in the rotation"
    assert step.changed == ["rotation"]
    run = Rotation.objects.get().runs.get(week_start=later)
    assert run.skipped and run.result == RunResult.SKIPPED

    call(rotation_tools.unskip_rotation_week, deps, week_start=later)
    assert not Rotation.objects.get().runs.filter(week_start=later, skipped=True).exists()


@pytest.mark.django_db
def test_skipping_a_week_that_landed_asks_first(sp, deps):
    start = on_with_a_landed_week(sp, deps)
    plan = Rotation.objects.get().runs.get(week_start=start).meal_plan

    with pytest.raises(ApprovalRequired) as asked:
        call(rotation_tools.skip_rotation_week, deps, approved=False, week_start=start)
    assert asked.value.metadata == {
        "question": f"Skip {rotation_tools.week_words(start)}? Sample week comes off your "
        "planner for that week."
    }
    assert MealPlan.objects.get(pk=plan.pk).state != PlanState.REMOVED

    step = call(rotation_tools.skip_rotation_week, deps, week_start=start)
    assert step.changed == ["rotation", "plan", "shopping"]
    assert MealPlan.objects.get(pk=plan.pk).state == PlanState.REMOVED
    assert Rotation.objects.get().runs.get(week_start=start).skipped


@pytest.mark.django_db
def test_a_week_must_be_a_monday(sp, deps):
    start = on_with_a_landed_week(sp, deps)
    error = refused(rotation_tools.skip_rotation_week, deps, week_start=start + WEEK + DAY)
    assert error == {"error": "invalid", "message": "Rotation weeks start on Monday."}


DAY = datetime.timedelta(days=1)


@pytest.mark.django_db(transaction=True)
def test_a_landed_skip_runs_through_a_turn(monkeypatch):
    sp = sample_plan()
    deps = CallieDeps(household=sp.household, actor=sp.household.owner)
    start = on_with_a_landed_week(sp, deps)
    plan = Rotation.objects.get().runs.get(week_start=start).meal_plan

    def model(messages):
        if last_returns(messages):
            return None
        return [ToolCallPart("skip_rotation_week", {"week_start": start.isoformat()})]

    scripted(monkeypatch, model)
    run = finish(start_turn_for(sp, "Skip next week"))
    assert run.state == RunState.WAITING
    assert turn_status(run)["confirmation"]["password"] is False
    assert MealPlan.objects.get(pk=plan.pk).state != PlanState.REMOVED

    run = finish(confirm_turn(run, approve=True))
    assert run.state == RunState.DONE
    assert MealPlan.objects.get(pk=plan.pk).state == PlanState.REMOVED
    assert [c["tool"] for c in run.tool_calls if c.get("changed")] == ["skip_rotation_week"]


def start_turn_for(sp, text):
    return start(sp.household, text)


@pytest.mark.django_db(transaction=True)
def test_approving_a_callie_draft_places_it(sp):
    deps = CallieDeps(household=sp.household, actor=sp.household.owner)
    call(rotation_tools.add_to_rotation, deps, callie_prompt="Easy dinners")
    rotation = Rotation.objects.get()
    rotation.is_on, rotation.started_on = True, first_week(sp)
    rotation.save()
    [run] = place_rotation_weeks(timezone.now())
    execute_run(run.generation_run_id)
    start = run.week_start
    assert call(rotation_tools.read_rotation, deps).data["drafts_waiting"] == [start.isoformat()]

    other = make_household("other")
    other_deps = CallieDeps(household=other, actor=other.owner)
    error = refused(rotation_tools.approve_rotation_draft, other_deps, week_start=start)
    assert error["error"] == "invalid"

    step = call(rotation_tools.approve_rotation_draft, deps, week_start=start)
    run.refresh_from_db()
    assert run.result == RunResult.PLACED and step.data["plan_id"] == run.meal_plan_id
    assert run.meal_plan.start_date == start


@pytest.mark.django_db
def test_skip_and_account_tools_are_destructive_over_mcp():
    for name in ["skip_rotation_week", "delete_account", "change_login_email"]:
        assert _kind(callie_tools.tools[name].tool_def.metadata) == "asks_first"
    assert _kind(callie_tools.tools["read_rotation"].tool_def.metadata) == "read"
    assert _kind(callie_tools.tools["add_to_rotation"].tool_def.metadata) == "write"


# Account


def confirmed(deps):
    """`deps` inside a turn whose yes came with the app's password check."""
    pending = {"approved": True, "reauthenticated": True}
    work = SimpleNamespace(run=SimpleNamespace(pending_confirmation=pending))
    return replace(deps, work=work)


def mcp(deps):
    return replace(deps, caller="Claude", agent="Claude")


@pytest.mark.django_db
def test_changing_the_login_email_asks_first_then_sends_a_link(sp, deps):
    with pytest.raises(ApprovalRequired) as asked:
        call(account_tools.change_login_email, deps, approved=False, new_email="New@Example.com")
    assert asked.value.metadata == {
        "question": "Change your login email to new@example.com? Callie sends a link there, and "
        "the change happens when you open it.",
        "password": True,
        "settings_url": "/settings/email/",
    }
    assert mail.outbox == [] and pending_email(sp.household.owner) is None
    # A yes without the app's password check changes nothing.
    error = refused(account_tools.change_login_email, deps, new_email="new@example.com")
    assert error["error"] == "needs_password" and mail.outbox == []

    step = call(account_tools.change_login_email, confirmed(deps), new_email="New@Example.com")
    assert step.summary == "Sent a link to new@example.com to confirm the new login email"
    assert pending_email(sp.household.owner) == "new@example.com"
    [sent] = mail.outbox
    assert sent.to == ["new@example.com"]
    assert "/settings/email/" in sent.body and sent.body.count("http") == 1
    assert get_user_model().objects.get(pk=sp.household.owner_id).email != "new@example.com"


@pytest.mark.django_db
def test_the_email_link_shares_the_settings_pages_resend_limit(sp, deps, client):
    owner = sp.household.owner
    client.force_login(owner)
    response = client.post(
        reverse("accounts:settings_email"), {"email": "new@example.com", "password": PASSWORD}
    )
    assert response.status_code == 302 and len(mail.outbox) == 1

    error = refused(account_tools.change_login_email, confirmed(deps), new_email="new@example.com")
    assert error["message"] == account_tools.WAIT
    assert len(mail.outbox) == 1


@pytest.mark.django_db
@pytest.mark.parametrize("email", ["not an email", "owner"])
def test_a_bad_new_email_is_refused(sp, deps, email):
    if email == "owner":
        email = sp.household.owner.email
    error = refused(account_tools.change_login_email, deps, approved=False, new_email=email)
    assert error["error"] == "invalid"


@pytest.mark.django_db
def test_a_reset_link_asks_first_and_never_takes_a_password(sp, deps):
    tool = callie_tools.tools["send_password_reset_link"]
    assert set(tool.tool_def.parameters_json_schema.get("properties", {})) == set()
    email = sp.household.owner.email
    with pytest.raises(ApprovalRequired) as asked:
        call(account_tools.send_password_reset_link, deps, approved=False)
    assert asked.value.metadata == {"question": f"Send a password reset link to {email}?"}
    assert mail.outbox == []

    step = call(account_tools.send_password_reset_link, deps)
    assert step.summary == f"Sent a password reset link to {email}"
    [sent] = mail.outbox
    assert sent.to == [email] and "/password/reset/key/" in sent.body
    assert refused(account_tools.send_password_reset_link, deps)["message"] == account_tools.WAIT


@pytest.mark.django_db
def test_account_tools_act_only_for_the_owner(sp, other):
    stranger = CallieDeps(household=sp.household, actor=other.actor)
    assert refused(account_tools.send_password_reset_link, stranger)["error"] == "invalid"
    assert refused(account_tools.delete_account, stranger, approved=False)["error"] == "invalid"
    assert mail.outbox == []


@pytest.mark.django_db
def test_deleting_asks_first_for_the_password(sp, deps):
    with pytest.raises(ApprovalRequired) as asked:
        call(account_tools.delete_account, deps, approved=False)
    assert asked.value.metadata == {
        "question": "Delete your account and the Sample household? Saved plans and recipes, "
        "the calendar, shopping and prep progress, and the rotation all go. This can't be "
        "undone.",
        "password": True,
        "settings_url": "/settings/delete/",
    }
    # A yes without the app's password check (or any yes outside a turn) deletes nothing.
    assert refused(account_tools.delete_account, deps)["error"] == "needs_password"
    assert Household.objects.filter(pk=sp.household.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("tool", "args", "path"),
    [
        (account_tools.delete_account, {}, "/settings/delete/"),
        (account_tools.change_login_email, {"new_email": "new@example.com"}, "/settings/email/"),
    ],
)
def test_over_mcp_deleting_and_email_changes_point_to_settings(sp, deps, tool, args, path):
    error = refused(tool, mcp(deps), **args)
    url = f"{settings.SITE_URL}{path}"
    assert error["error"] == "use_settings" and error["url"] == url and url in error["message"]
    assert Household.objects.filter(pk=sp.household.pk).exists()
    assert pending_email(sp.household.owner) is None and mail.outbox == []


def delete_turn(monkeypatch, sp):
    def model(messages):
        if last_returns(messages):
            return None
        return [ToolCallPart("delete_account", {})]

    scripted(monkeypatch, model)
    run = finish(start(sp.household, "Delete my account"))
    assert run.state == RunState.WAITING
    confirmation = turn_status(run)["confirmation"]
    assert confirmation["password"] is True and confirmation["settings_url"] == "/settings/delete/"
    return run


@pytest.mark.django_db(transaction=True)
def test_in_the_app_a_yes_needs_the_password(monkeypatch, client):
    sp = sample_plan()
    owner = sp.household.owner
    owner.set_password(PASSWORD)
    owner.save()
    run = delete_turn(monkeypatch, sp)

    with pytest.raises(PasswordNeeded):
        confirm_turn(run, approve=True)
    client.force_login(owner)
    url = reverse("ai:turn_confirm", args=[run.pk])
    response = client.post(url, {"approve": "yes"}, content_type="application/json")
    assert response.status_code == 400
    response = client.post(
        url, {"approve": True, "password": "wrong"}, content_type="application/json"
    )
    assert response.json() == {"error": "That isn't your password."}
    assert GenerationRun.objects.get(pk=run.pk).state == RunState.WAITING

    response = client.post(
        url, {"approve": True, "password": PASSWORD}, content_type="application/json"
    )
    assert response.status_code == 200
    assert GenerationRun.objects.get(pk=run.pk).pending_confirmation["reauthenticated"] is True
    execute_run(run.pk)
    assert not get_user_model().objects.filter(pk=owner.pk).exists()
    assert not GenerationRun.objects.filter(pk=run.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_the_chat_card_points_to_settings_until_it_has_a_password_field(monkeypatch, client):
    sp = sample_plan()
    owner = sp.household.owner
    owner.set_password(PASSWORD)
    owner.save()
    run = delete_turn(monkeypatch, sp)
    client.force_login(owner)
    url = reverse("ai:chat_answer", args=[run.pk])

    response = client.post(url, {"approve": "yes"})
    assert response.status_code == 200
    page = response.content.decode()
    assert "Do it in Settings instead" in page and 'href="/settings/delete/"' in page
    assert GenerationRun.objects.get(pk=run.pk).state == RunState.WAITING

    # Once the card sends a password (#66b), it's checked like the JSON confirm.
    response = client.post(url, {"approve": "yes", "password": "wrong"})
    assert "That isn&#x27;t your password." in response.content.decode()
    client.post(url, {"approve": "yes", "password": PASSWORD})
    assert GenerationRun.objects.get(pk=run.pk).pending_confirmation["reauthenticated"] is True


@pytest.mark.django_db(transaction=True)
def test_cancel_needs_no_password(monkeypatch):
    sp = sample_plan()
    run = delete_turn(monkeypatch, sp)
    run = finish(confirm_turn(run, approve=False))
    assert run.state == RunState.DONE
    assert Household.objects.filter(pk=sp.household.pk).exists()
