"""Invite limits across households (#219): one address gets a few invite emails an hour."""

import datetime

import pytest
from django.utils import timezone

from accounts.households import MAX_SENDS_PER_ADDRESS, RESEND_WAIT, InviteError, create_invite
from accounts.models import Invite, Role
from tests.test_household_roles import make_household

pytestmark = pytest.mark.django_db

TARGET = "pat@example.com"


def invite(household, email=TARGET):
    return create_invite(household, household.owner, email, Role.ADULT)


def test_one_address_gets_at_most_a_few_invites_an_hour_from_all_households():
    homes = [make_household(f"home{n}") for n in range(MAX_SENDS_PER_ADDRESS + 1)]
    for home in homes[:-1]:
        invite(home)

    with pytest.raises(InviteError) as error:
        invite(homes[-1])

    assert str(error.value) == RESEND_WAIT
    assert Invite.objects.filter(email=TARGET).count() == MAX_SENDS_PER_ADDRESS
    invite(homes[-1], "sam@example.com")  # other addresses still go out


def test_the_address_cap_clears_after_an_hour():
    homes = [make_household(f"home{n}") for n in range(MAX_SENDS_PER_ADDRESS + 1)]
    for home in homes[:-1]:
        invite(home, TARGET.upper())  # the cap matches addresses in any case
    Invite.objects.update(created_at=timezone.now() - datetime.timedelta(hours=1, minutes=1))

    invite(homes[-1])

    assert Invite.objects.filter(email=TARGET).count() == MAX_SENDS_PER_ADDRESS + 1
