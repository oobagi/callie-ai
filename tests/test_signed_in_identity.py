"""An Adult who joined by invite is themselves, not the Owner (#242)."""

import re

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from accounts.households import accept_invite, create_invite
from accounts.models import Role
from accounts.profiles import profile_id
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db


@pytest.fixture
def home():
    """The sample household: Owner Jo (profile "Jo"), plus profiles Max and Lily. Max joins by
    invite with his own login."""
    sp = sample_plan()
    owner = sp.household.owner
    owner.first_name = "Jo"
    owner.save()
    EmailAddress.objects.create(user=owner, email=owner.email, primary=True, verified=True)
    _invite, token = create_invite(sp.household, owner, "max@example.com", Role.ADULT)
    max_user = get_user_model().objects.create_user(
        "max", "max@example.com", "plum-kettle-49", first_name="Max"
    )
    EmailAddress.objects.create(user=max_user, email=max_user.email, primary=True, verified=True)
    accept_invite(max_user, token)
    return sp, owner, max_user


def html(user, name, **params):
    client = Client()
    client.force_login(user)
    response = client.get(reverse(name), params)
    assert response.status_code == 200
    return response.content.decode()


def names(page, css):
    pattern = rf'class="{css}">\s*([^<]*?)\s*<'
    return re.findall(pattern, page)


def test_the_shell_shows_the_signed_in_adult(home):
    _sp, _owner, max_user = home
    page = html(max_user, "planning:planner")
    assert names(page, "account-menu__name") == ["Max"]
    assert names(page, "account-row__name") == ["Max"]
    assert 'class="avatar' in page and ">M</span>" in page


def test_people_marks_the_signed_in_login_as_you(home):
    sp, owner, max_user = home
    as_max = names(html(max_user, "accounts:settings_people"), "settings-person-link__name")
    assert as_max == ["Jo", "You", "Lily"]
    as_owner = names(html(owner, "accounts:settings_people"), "settings-person-link__name")
    assert as_owner == ["You", "Max", "Lily"]


def test_profile_follows_the_login(home):
    sp, owner, max_user = home
    assert profile_id(owner) == sp.members["jo"].pk
    assert profile_id(max_user) == sp.members["max"].pk


def test_a_joined_login_without_a_matching_profile_is_nobody(home):
    sp, _owner, max_user = home
    sp.members["max"].delete()
    max_user = get_user_model().objects.get(pk=max_user.pk)
    assert profile_id(max_user) is None
    people = names(html(max_user, "accounts:settings_people"), "settings-person-link__name")
    assert people == ["Jo", "Lily"]


def test_nutrition_tabs_label_the_signed_in_adult(home):
    sp, _owner, max_user = home
    client = Client()
    client.force_login(max_user)
    response = client.get(reverse("planning:nutrition"), {"week": sp.sunday.isoformat()})
    labels = [tab["label"] for tab in response.context["tabs"]]
    assert labels == ["You", "Jo", "Lily", "Everyone"]


def test_settings_overview_and_allergens_mark_the_signed_in_login(home):
    _sp, owner, max_user = home
    for user, expected in ((max_user, ["Jo", "You", "Lily"]), (owner, ["You", "Max", "Lily"])):
        client = Client()
        client.force_login(user)
        groups = client.get(reverse("accounts:settings")).context["groups"]
        people = next(rows for key, _title, rows in groups if key == "people")
        assert [label for _url, label, _value in people] == expected
        page = client.get(reverse("accounts:settings_section", args=["allergens"]))
        assert [
            r["name"] if not r["is_you"] else "You" for r in page.context["restrictions"]
        ] == expected
