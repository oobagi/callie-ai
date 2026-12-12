"""Household invites and roles: Owner, Adult, Child (#210)."""

import datetime
import re

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.deletion import delete_account
from accounts.households import (
    InviteError,
    accept_invite,
    create_invite,
    find_invite,
    leave_household,
)
from accounts.models import Household, Invite, Membership, Role
from accounts.scoping import Action, acting_households, can, household_and_role
from ai.models import GenerationRun, RunKind, RunState
from ai.runs import start_run
from ai.work import NOT_OWNER, _owner_problem
from planning.models import ChangeSource, MealPlan, PrepTask
from planning.services.batches import rebuild_batches
from planning.services.edits import Actor, ChangeServings, apply_edit
from planning.services.prep import rebuild_prep, set_prep_check
from planning.services.shopping import add_custom_item, rebuild_shopping
from rotation.models import Rotation, RotationEntry, RunResult
from rotation.services.placement import place_rotation_weeks
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db

PASSWORD = "plum-kettle-49"


def make_user(name, *, verified=True):
    email = f"{name}@example.com"
    user = get_user_model().objects.create_user(name, email, PASSWORD, first_name=name.title())
    EmailAddress.objects.create(user=user, email=email, primary=True, verified=verified)
    return user


def make_household(name):
    return Household.objects.create(owner=make_user(name), name=name.title(), cook_days=[6])


def join(user, household, role=Role.ADULT):
    return Membership.objects.create(user=user, household=household, role=role)


def signed_in(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def sp():
    plan = sample_plan()
    rebuild_batches(plan.plan)
    rebuild_shopping(plan.plan)
    rebuild_prep(plan.plan)
    owner = plan.household.owner
    EmailAddress.objects.update_or_create(
        user=owner, email=owner.email, defaults={"primary": True, "verified": True}
    )
    return plan


@pytest.fixture
def adult(sp):
    user = make_user("ada")
    join(user, sp.household, Role.ADULT)
    return user


@pytest.fixture
def child(sp):
    user = make_user("kit")
    join(user, sp.household, Role.CHILD)
    return user


def invite_token(household, email, role=Role.ADULT):
    _invite, token = create_invite(household, household.owner, email, role)
    return token


# --- Scoping -----------------------------------------------------------------------------------


def test_owner_and_members_resolve_the_household_with_their_role(sp, adult, child):
    assert household_and_role(sp.household.owner) == (sp.household, Role.OWNER)
    assert household_and_role(adult) == (sp.household, Role.ADULT)
    assert household_and_role(child) == (sp.household, Role.CHILD)
    assert household_and_role(make_user("loner")) == (None, None)


def test_what_each_role_may_do():
    assert all(can(Role.OWNER, action) for action in Action)
    assert [a for a in Action if can(Role.ADULT, a)] == [Action.VIEW, Action.CHECK, Action.EDIT]
    assert [a for a in Action if can(Role.CHILD, a)] == [Action.VIEW, Action.CHECK]
    assert not can(None, Action.VIEW)


def test_members_see_the_households_pages(sp, adult, child):
    for user in (adult, child):
        client = signed_in(user)
        assert client.get(reverse("planning:planner")).status_code == 200
        assert client.get(reverse("planning:shopping")).status_code == 200
        assert client.get(reverse("catalog:recipe", args=[sp.rice.recipe_id])).status_code == 200


def test_another_households_ids_are_still_404_for_members(sp, adult):
    other = make_household("other")
    plan = MealPlan.objects.create(household=other, start_date=sp.sunday, days=1)
    coffee = add_custom_item(other, "Coffee")
    client = signed_in(adult)
    assert client.get(reverse("planning:dated_plan", args=[plan.pk])).status_code == 404
    check = client.post(reverse("planning:shopping_check"), {"item": coffee.pk, "checked": "true"})
    assert check.status_code == 404


# --- Child ------------------------------------------------------------------------------------


def test_a_child_checks_off_shopping_and_prep(sp, child):
    client = signed_in(child)
    item = sp.plan.shopping_items.first()
    response = client.post(reverse("planning:shopping_check"), {"item": item.pk, "checked": "true"})
    assert response.status_code in (200, 302)
    item.refresh_from_db()
    assert item.checked
    task = PrepTask.objects.filter(batch__plan=sp.plan).first()
    response = client.post(reverse("planning:prep_check", args=[task.pk]), {"checked": "on"})
    assert response.status_code == 302
    task.refresh_from_db()
    assert task.checked


@pytest.mark.parametrize(
    ("method", "name", "args", "data"),
    [
        ("post", "planning:shopping_add", [], {"name": "Coffee"}),
        ("post", "planning:shopping_clear", [], {}),
        ("post", "planning:plan_rename", ["template"], {"name": "Mine"}),
        ("post", "planning:plan_archive", ["template"], {}),
        ("post", "accounts:settings_theme", [], {"theme": "dark"}),
        ("post", "accounts:settings_section", ["household"], {"household_name": "Mine"}),
        ("get", "accounts:settings_section", ["household"], {}),
        ("get", "accounts:settings_people", [], {}),
        ("get", "accounts:settings_plan", [], {}),
        ("get", "planning:generate", [], {}),
        ("post", "planning:generate", [], {}),
        ("get", "ai:chat", [], {}),
        ("post", "ai:chat_send", [], {"text": "Hi"}),
        ("post", "ai:turn_start", [], {"text": "Hi"}),
        ("post", "rotation:switch", [], {"on": "1"}),
        ("get", "accounts:settings_invite", [], {}),
    ],
)
def test_a_child_cant_edit_or_use_callie(sp, child, method, name, args, data):
    targets = {"template": sp.template.pk}
    url = reverse(name, args=[targets.get(a, a) for a in args])
    response = getattr(signed_in(child), method)(url, data)
    assert response.status_code == 403
    sp.household.refresh_from_db()
    assert sp.household.theme == "light"
    assert not sp.household.ai_runs.exists()


def test_child_settings_show_only_their_login_and_members(sp, child):
    html = signed_in(child).get(reverse("accounts:settings")).content.decode()
    assert "Who can sign in" in html and "Leave household" in html
    assert "Password" in html and "Delete account" in html
    assert "Household name" not in html and "Callie plan" not in html
    assert "Dark mode" not in html and "Invite someone" not in html
    assert "Connected agents" not in html


def test_a_child_has_no_ask_callie_dock(sp, child, adult):
    assert "ask-dock" not in signed_in(child).get(reverse("planning:planner")).content.decode()
    assert "ask-dock" in signed_in(adult).get(reverse("planning:planner")).content.decode()


def edit_servings(sp, user):
    meal = sp.meals["rice_600"]
    plan = MealPlan.objects.get(pk=sp.plan.pk)
    return apply_edit(plan, ChangeServings(meal, 3), plan.revision, Actor(user, "manual"))


def test_services_refuse_a_child_edit(sp, child):
    with pytest.raises(MealPlan.DoesNotExist):
        edit_servings(sp, child)
    task = PrepTask.objects.filter(batch__plan=sp.plan).first()
    set_prep_check(task, True, child)  # ticking is allowed
    assert not acting_households(child).exists()
    assert list(acting_households(child, Action.CHECK)) == [{"pk": sp.household.pk}]


# --- Adult ------------------------------------------------------------------------------------


def test_an_adult_edits_the_household(sp, adult):
    client = signed_in(adult)
    response = client.post(reverse("planning:plan_rename", args=[sp.template.pk]), {"name": "Ours"})
    assert response.status_code == 302
    sp.template.refresh_from_db()
    assert sp.template.name == "Ours"
    response = client.post(reverse("accounts:settings_theme"), {"theme": "dark"})
    assert response.status_code == 302
    sp.household.refresh_from_db()
    assert sp.household.theme == "dark"


@pytest.mark.parametrize(
    ("method", "name", "args"),
    [
        ("get", "accounts:settings_invite", []),
        ("post", "accounts:settings_invite", []),
        ("post", "accounts:settings_member_role", ["member"]),
        ("post", "accounts:settings_member_remove", ["member"]),
        ("post", "accounts:settings_invite_revoke", ["invite"]),
        ("get", "accounts:settings_agents", []),
        ("post", "accounts:settings_agent_revoke", [1]),
    ],
)
def test_owner_only_actions_are_403_for_adults_and_children(sp, adult, child, method, name, args):
    invite = create_invite(sp.household, sp.household.owner, "new@example.com", Role.ADULT)[0]
    targets = {"member": child.membership.pk, "invite": invite.pk}
    url = reverse(name, args=[targets.get(a, a) for a in args])
    for user in (adult, child):
        response = getattr(signed_in(user), method)(
            url, {"email": "x@example.com", "role": "adult"}
        )
        assert response.status_code == 403
    invite.refresh_from_db()
    assert invite.revoked_at is None
    assert Membership.objects.filter(pk=child.membership.pk, role=Role.CHILD).exists()


def test_an_adult_cant_connect_an_agent(sp, adult):
    url = reverse("oauth2_provider:authorize") + "?code_challenge_method=S256"
    assert signed_in(adult).get(url).status_code == 403


def test_adult_settings_hide_member_management_and_agents(sp, adult, child):
    html = signed_in(adult).get(reverse("accounts:settings")).content.decode()
    assert "Household name" in html and "Leave household" in html
    assert "Invite someone" not in html and "Connected agents" not in html
    assert "Manage" not in html


# --- AI ---------------------------------------------------------------------------------------


def test_adults_start_ai_runs_and_children_cant(sp, adult, child):
    with pytest.raises(PermissionDenied):
        start_run(sp.household, RunKind.AGENT_TURN, {"text": "hi"}, actor=child)
    run = start_run(sp.household, RunKind.AGENT_TURN, {"text": "hi"}, actor=adult)
    assert run.household == sp.household
    assert _owner_problem(run) == ""
    adult.membership.delete()  # removed while the run waits
    run = GenerationRun.objects.get(pk=run.pk)
    assert _owner_problem(run) == NOT_OWNER


def test_an_adults_chat_counts_against_the_shared_household(sp, adult):
    response = signed_in(adult).post(reverse("ai:chat_send"), {"text": "Plan dinner"})
    assert response.status_code == 200
    run = sp.household.ai_runs.get()
    assert run.actor == adult
    # One household, one allowance: no row or limit belongs to the member.
    assert not GenerationRun.objects.exclude(household=sp.household).exists()


# --- Invites ----------------------------------------------------------------------------------


def test_owner_invites_by_email_and_the_token_is_stored_hashed(sp):
    client = signed_in(sp.household.owner)
    response = client.post(
        reverse("accounts:settings_invite"), {"email": "New@Example.com", "role": "child"}
    )
    assert response.status_code == 302
    invite = Invite.objects.get()
    assert (invite.email, invite.role) == ("new@example.com", Role.CHILD)
    lifetime = invite.expires_at - invite.created_at
    assert abs(lifetime - datetime.timedelta(days=7)) < datetime.timedelta(seconds=5)
    [message] = mail.outbox
    assert message.to == ["new@example.com"]
    token = re.search(r"/invite/([^/\s]+)/", message.body).group(1)
    assert token not in invite.token_hash
    assert find_invite(token) == invite
    html = client.get(reverse("accounts:settings")).content.decode()
    assert "new@example.com" in html and "Invited · Child" in html


def test_the_invite_form_defaults_to_adult(sp):
    html = signed_in(sp.household.owner).get(reverse("accounts:settings_invite")).content.decode()
    assert re.search(r'value="adult"\s+checked', html)


def test_inviting_someone_already_in_the_household_is_refused(sp, adult):
    with pytest.raises(InviteError):
        create_invite(sp.household, sp.household.owner, adult.email, Role.ADULT)
    with pytest.raises(InviteError):
        create_invite(sp.household, sp.household.owner, sp.household.owner.email, Role.ADULT)


def test_a_login_with_no_household_simply_joins(sp):
    user = make_user("newbie")
    token = invite_token(sp.household, user.email, Role.CHILD)
    response = signed_in(user).post(reverse("accounts:invite", args=[token]), {"action": "join"})
    assert response.status_code == 302
    assert household_and_role(user) == (sp.household, Role.CHILD)
    assert Invite.objects.get().accepted_at is not None


def test_invites_are_single_use(sp):
    token = invite_token(sp.household, "pat@example.com")
    accept_invite(make_user("pat"), token)
    Membership.objects.all().delete()
    with pytest.raises(InviteError, match="already used"):
        accept_invite(get_user_model().objects.get(email="pat@example.com"), token)


def test_expired_invites_fail(sp):
    token = invite_token(sp.household, "pat@example.com")
    Invite.objects.update(expires_at=timezone.now() - datetime.timedelta(seconds=1))
    with pytest.raises(InviteError, match="expired"):
        accept_invite(make_user("pat"), token)
    response = Client().get(reverse("accounts:invite", args=[token]))
    assert response.status_code == 404
    assert "expired" in response.content.decode()


def test_revoked_invites_fail(sp):
    token = invite_token(sp.household, "pat@example.com")
    invite = Invite.objects.get()
    signed_in(sp.household.owner).post(reverse("accounts:settings_invite_revoke", args=[invite.pk]))
    with pytest.raises(InviteError, match="cancelled"):
        accept_invite(make_user("pat"), token)


def test_inviting_again_replaces_the_old_link(sp):
    old = invite_token(sp.household, "pat@example.com")
    Invite.objects.update(created_at=timezone.now() - datetime.timedelta(hours=2))
    new = invite_token(sp.household, "pat@example.com")
    user = make_user("pat")
    with pytest.raises(InviteError):
        accept_invite(user, old)
    accept_invite(user, new)


def test_the_email_must_match_and_be_verified(sp):
    token = invite_token(sp.household, "pat@example.com")
    with pytest.raises(InviteError, match="pat@example.com"):
        accept_invite(make_user("sam"), token)
    unverified = make_user("pat", verified=False)
    with pytest.raises(InviteError):
        accept_invite(unverified, token)
    html = signed_in(unverified).get(reverse("accounts:invite", args=[token])).content.decode()
    assert "Send confirm link" in html
    response = signed_in(unverified).post(
        reverse("accounts:invite", args=[token]), {"action": "join"}
    )
    assert response.status_code == 400
    assert not Membership.objects.exists()


def test_a_wrong_login_is_told_whose_invite_it_is(sp):
    token = invite_token(sp.household, "pat@example.com")
    html = signed_in(make_user("sam")).get(reverse("accounts:invite", args=[token])).content
    assert b"This invite is for pat@example.com" in html


def test_another_households_invite_cant_be_revoked(sp):
    other = make_household("other")
    invite = create_invite(other, other.owner, "pat@example.com", Role.ADULT)[0]
    response = signed_in(sp.household.owner).post(
        reverse("accounts:settings_invite_revoke", args=[invite.pk])
    )
    assert response.status_code == 404
    invite.refresh_from_db()
    assert invite.revoked_at is None


def test_a_visitor_logs_in_and_comes_back(sp):
    token = invite_token(sp.household, "pat@example.com")
    html = Client().get(reverse("accounts:invite", args=[token])).content.decode()
    assert f"/login/?next=/invite/{token}/" in html


def test_a_visitor_makes_a_login_for_the_invited_address_then_joins(sp):
    token = invite_token(sp.household, "pat@example.com")
    client = Client()
    url = reverse("accounts:invite", args=[token])
    response = client.post(url, {"action": "signup", "name": "Pat", "password": PASSWORD})
    assert response.status_code == 302
    user = get_user_model().objects.get(email="pat@example.com")
    assert household_and_role(user) == (None, None)  # no household until they say yes
    assert EmailAddress.objects.get(user=user).verified
    assert b"Join household" in client.get(url).content
    client.post(url, {"action": "join"})
    assert household_and_role(user) == (sp.household, Role.ADULT)


# --- Joining by choice, leaving, removal ------------------------------------------------------


def test_an_owner_joins_by_choice_and_keeps_their_household(sp):
    mine = make_household("rae")
    MealPlan.objects.create(household=mine, start_date=sp.sunday, days=1)
    token = invite_token(sp.household, "rae@example.com")
    client = signed_in(mine.owner)
    html = client.get(reverse("accounts:invite", args=[token])).content.decode()
    assert "stays saved" in html
    client.post(reverse("accounts:invite", args=[token]), {"action": "join"})
    assert household_and_role(mine.owner) == (sp.household, Role.ADULT)
    assert Household.objects.filter(pk=mine.pk).exists()
    assert mine.meal_plans.count() == 1

    response = client.post(reverse("accounts:settings_leave"))
    assert response.status_code == 302
    assert household_and_role(mine.owner) == (mine, Role.OWNER)
    assert mine.meal_plans.count() == 1


def test_one_household_at_a_time(sp, adult):
    other = make_household("other")
    token = invite_token(other, adult.email)
    with pytest.raises(InviteError, match="Leave it first"):
        accept_invite(adult, token)


def test_removing_a_member_takes_effect_on_their_next_request(sp, adult):
    client = signed_in(adult)
    assert client.get(reverse("planning:planner")).status_code == 200
    response = signed_in(sp.household.owner).post(
        reverse("accounts:settings_member_remove", args=[adult.membership.pk])
    )
    assert response.status_code == 302
    response = client.get(reverse("planning:planner"))
    assert response.status_code == 404
    assert "not in a household" in response.content.decode()


def test_owner_changes_a_role(sp, adult):
    response = signed_in(sp.household.owner).post(
        reverse("accounts:settings_member_role", args=[adult.membership.pk]), {"role": "child"}
    )
    assert response.status_code == 302
    assert household_and_role(adult)[1] == Role.CHILD
    assert (
        signed_in(adult).post(reverse("planning:shopping_add"), {"name": "Tea"}).status_code == 403
    )


def test_owner_cant_make_someone_an_owner(sp, adult):
    response = signed_in(sp.household.owner).post(
        reverse("accounts:settings_member_role", args=[adult.membership.pk]), {"role": "owner"}
    )
    assert response.status_code == 404
    assert household_and_role(adult)[1] == Role.ADULT


def test_owner_cant_leave(sp):
    assert not leave_household(sp.household.owner)
    assert signed_in(sp.household.owner).post(reverse("accounts:settings_leave")).status_code == 404


def test_owner_manages_members_from_settings(sp, adult):
    html = signed_in(sp.household.owner).get(reverse("accounts:settings")).content.decode()
    assert "Invite someone" in html and "Ada" in html and "Manage" in html
    assert f'data-bs-target="#member-{Membership.objects.get(user=adult).pk}"' in html
    assert "Leave household" not in html


# --- Deletion ---------------------------------------------------------------------------------


def test_owner_deletion_removes_memberships_and_invites(sp, adult):
    invite_token(sp.household, "pat@example.com")
    delete_account(sp.household.owner)
    assert not Membership.objects.exists() and not Invite.objects.exists()
    assert get_user_model().objects.filter(pk=adult.pk).exists()
    assert household_and_role(adult) == (None, None)


def test_a_member_deleting_their_login_keeps_the_household(sp, adult):
    delete_account(adult)
    assert Household.objects.filter(pk=sp.household.pk).exists()
    assert sp.household.meal_plans.exists()
    assert not Membership.objects.exists()


def test_member_delete_page_says_the_household_stays(sp, adult):
    html = signed_in(adult).get(reverse("accounts:settings_delete")).content.decode()
    assert "stay for everyone else" in html


# --- Edits record the member ------------------------------------------------------------------


def test_member_edits_are_recorded_as_them(sp, adult):
    change = edit_servings(sp, adult)
    assert (change.actor, change.source) == (adult, ChangeSource.MANUAL)


def test_a_removed_member_cant_edit_through_services(sp, adult):
    adult.membership.delete()
    with pytest.raises(MealPlan.DoesNotExist):
        edit_servings(sp, adult)


# --- Fix round 1 ------------------------------------------------------------------------------


def test_invite_emails_are_capped_per_household_per_day(sp):
    client = signed_in(sp.household.owner)
    url = reverse("accounts:settings_invite")
    for n in range(10):
        assert client.post(url, {"email": f"p{n}@example.com", "role": "adult"}).status_code == 302
    response = client.post(url, {"email": "p10@example.com", "role": "adult"})
    assert response.status_code == 400
    assert "sent 10 invites today" in response.content.decode()
    assert len(mail.outbox) == 10
    Invite.objects.update(created_at=timezone.now() - datetime.timedelta(days=1, minutes=1))
    assert client.post(url, {"email": "p10@example.com", "role": "adult"}).status_code == 302
    assert len(mail.outbox) == 11


def test_reinviting_an_address_resends_at_most_once_an_hour(sp):
    client = signed_in(sp.household.owner)
    url = reverse("accounts:settings_invite")
    client.post(url, {"email": "pat@example.com", "role": "adult"})
    response = client.post(url, {"email": "pat@example.com", "role": "adult"})
    assert response.status_code == 400
    assert "in the last hour" in response.content.decode()
    assert len(mail.outbox) == 1
    Invite.objects.update(created_at=timezone.now() - datetime.timedelta(hours=1, minutes=1))
    assert client.post(url, {"email": "pat@example.com", "role": "adult"}).status_code == 302
    assert len(mail.outbox) == 2


def test_an_owners_rotation_still_places_while_they_are_away(sp):
    sp.household.timezone = "America/Los_Angeles"
    sp.household.save(update_fields=["timezone"])
    rotation = Rotation.objects.create(
        household=sp.household, is_on=True, started_on=datetime.date(2026, 12, 21)
    )
    RotationEntry.objects.create(rotation=rotation, position=0, template=sp.template)
    other = make_household("other")
    join(sp.household.owner, other)

    monday = datetime.datetime(2026, 12, 14, 8, 30, tzinfo=datetime.UTC)
    [run] = place_rotation_weeks(monday)

    assert (run.result, run.reason) == (RunResult.PLACED, "")
    assert run.meal_plan.household == sp.household
    assert household_and_role(sp.household.owner) == (other, Role.ADULT)


def test_an_owner_with_members_cant_join_elsewhere(sp, adult):
    other = make_household("other")
    owner = sp.household.owner
    token = invite_token(other, owner.email)
    client = signed_in(owner)
    html = client.get(reverse("accounts:invite", args=[token])).content.decode()
    assert "Remove them in Settings first" in html and "Join household" not in html
    with pytest.raises(InviteError, match="other members"):
        accept_invite(owner, token)
    assert household_and_role(owner) == (sp.household, Role.OWNER)


def test_two_accepts_at_once_get_a_plain_error(sp, monkeypatch):
    user = make_user("pat")
    token = invite_token(sp.household, user.email)
    other = make_household("other")
    create = Membership.objects.create

    def racing(**fields):  # another accept lands between the check and the insert
        Membership.objects.bulk_create([Membership(user=user, household=other)])
        return create(**fields)

    monkeypatch.setattr(Membership.objects, "create", racing)
    with pytest.raises(InviteError, match="Leave it first"):
        accept_invite(user, token)
    assert not Membership.objects.filter(household=sp.household).exists()
    assert Invite.objects.get().accepted_at is None


def test_a_member_deleting_their_login_cancels_their_ai_runs(sp, adult):
    mine = start_run(sp.household, RunKind.AGENT_TURN, {"text": "hi"}, actor=adult)
    delete_account(adult)
    mine.refresh_from_db()
    assert mine.state == RunState.CANCELLED
    assert Household.objects.filter(pk=sp.household.pk).exists()


# --- Fix round 2 ------------------------------------------------------------------------------


def test_an_unverified_owner_confirms_their_email_before_inviting():
    household = make_household("sam")
    owner = household.owner
    EmailAddress.objects.filter(user=owner).update(verified=False)
    client = signed_in(owner)
    url = reverse("accounts:settings_invite")

    html = client.get(url).content.decode()
    assert "Confirm your email first" in html and "Send confirm link" in html
    assert 'name="email"' not in html

    response = client.post(url, {"email": "pat@example.com", "role": "adult"})
    assert response.status_code == 302
    assert not Invite.objects.exists()
    [sent] = mail.outbox
    assert sent.to == [owner.email] and "pat@example.com" not in sent.body
    with pytest.raises(InviteError, match="Confirm your email"):
        create_invite(household, owner, "pat@example.com", Role.ADULT)


def test_invite_sends_are_capped_per_ip():
    cache.clear()
    url = reverse("accounts:settings_invite")
    owners = [make_household(name).owner for name in ("ann", "bo", "cy")]
    for n in range(20):  # 10 a day per household, so two households reach 20
        client = signed_in(owners[n // 10])
        response = client.post(url, {"email": f"p{n}@example.com", "role": "adult"})
        assert response.status_code == 302
    response = signed_in(owners[2]).post(url, {"email": "p20@example.com", "role": "adult"})
    assert response.status_code == 400
    assert "from this network" in response.content.decode()
    assert len(mail.outbox) == 20
    other_ip = signed_in(owners[2]).post(
        url, {"email": "p20@example.com", "role": "adult"}, REMOTE_ADDR="10.0.0.2"
    )
    assert other_ip.status_code == 302


def test_an_owner_joining_elsewhere_cancels_their_households_invites(sp):
    owner = sp.household.owner
    pending = invite_token(sp.household, "pat@example.com")
    other = make_household("other")
    accept_invite(owner, invite_token(other, owner.email))

    assert find_invite(pending).revoked_at is not None
    pat = make_user("pat")
    with pytest.raises(InviteError, match="invite was cancelled"):
        accept_invite(pat, pending)
    assert household_and_role(pat) == (None, None)


def test_an_invite_from_an_owner_who_is_away_is_refused(sp):
    owner = sp.household.owner
    pat = make_user("pat")
    token = invite_token(sp.household, pat.email)
    join(owner, make_household("other"))  # joined without the accept flow, so nothing revoked

    html = signed_in(pat).get(reverse("accounts:invite", args=[token])).content.decode()
    assert "has joined another household" in html and "Join household" not in html
    with pytest.raises(InviteError, match="has joined another household"):
        accept_invite(pat, token)
    assert household_and_role(pat) == (None, None)
