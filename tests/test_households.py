"""Households, onboarding answers, create_account, and scoping helpers (#5)."""

from decimal import Decimal

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, models, transaction
from django.http import Http404
from django.test import RequestFactory
from pydantic import ValidationError as SchemaError

from accounts.models import ONBOARDING_DONE, Household, HouseholdMember
from accounts.onboarding import OnboardingAnswers, Step
from accounts.scoping import (
    StaleRevision,
    check_revision,
    get_for_household_or_404,
    get_household,
)
from accounts.services import create_account

PASSWORD = "plum-kettle-49"


def full_answers(**overrides):
    data = {
        "household_name": "Rivera home",
        "timezone": "America/Los_Angeles",
        "units": "us",
        "people": [
            {"name": "You", "portion_size": "1"},
            {
                "name": "Sam",
                "portion_size": "0.5",
                "diet": [{"name": "Vegetarian", "firm": True}],
                "allergens": [{"name": "Peanut"}],
                "dislikes": ["Olives"],
            },
        ],
        "goals": ["save_time", "budget"],
        "meals": ["lunch", "dinner"],
        "snacks": 2,
        "diet": [{"name": "Low sodium", "firm": False}],
        "allergens": [],
        "dislikes": ["Cilantro", "Mushy peas"],
        "cuisines": ["Mexican", "Thai"],
        "cuisine_notes": "Spicy is fine.",
        "cook_days": [6, 2],
        "effort": "medium",
        "repeat_tolerance": "high",
        "leftovers": True,
        "completed_steps": [s.value for s in Step if s != Step.ACCOUNT],
    }
    data.update(overrides)
    return OnboardingAnswers.model_validate(data)


def make_household(email):
    return create_account(OnboardingAnswers(), email, PASSWORD).household


# --- OnboardingAnswers -----------------------------------------------------------------------


def test_defaults_match_the_visible_defaults():
    answers = OnboardingAnswers()
    assert [p.name for p in answers.people] == ["You"]
    assert answers.people[0].portion_size == 1
    assert answers.meals == ["breakfast", "lunch", "dinner"]
    assert answers.snacks == 0
    assert answers.units == "metric"
    # Never inferred: allergens, cooking availability.
    assert answers.allergens is None
    assert answers.cook_days is None
    assert answers.next_step() == Step.HOUSEHOLD


@pytest.mark.parametrize(
    "overrides",
    [
        {"timezone": "Mars/Olympus"},
        {"people": []},
        {"people": [{"name": "You", "portion_size": "0"}]},
        {"people": [{"name": f"P{i}"} for i in range(9)]},
        {"meals": []},
        {"snacks": 4},
        {"snacks": -1},
        {"cook_days": [7]},
        {"allergens": [{"name": "Peanut"}, {"name": "peanut"}]},
        {"surprise": True},
    ],
)
def test_invalid_answers_rejected(overrides):
    with pytest.raises(SchemaError):
        full_answers(**overrides)


def test_answers_round_trip_through_the_session():
    session = {}
    full_answers().to_session(session)
    assert OnboardingAnswers.from_session(session) == full_answers()
    assert OnboardingAnswers.from_session({}) is None


def test_next_step_skips_completed():
    answers = full_answers(completed_steps=["household", "people"])
    assert answers.next_step() == Step.GOALS
    assert full_answers().next_step(done={Step.ACCOUNT}) is None


# --- create_account --------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_account_stores_every_answer():
    user = create_account(full_answers(), " Cook@Example.com ", PASSWORD, name="Ana")
    household = user.household

    assert user.email == "cook@example.com"
    assert user.first_name == "Ana"
    assert user.check_password(PASSWORD)
    assert EmailAddress.objects.get(user=user).email == "cook@example.com"

    assert household.name == "Rivera home"
    assert household.timezone == "America/Los_Angeles"
    assert household.units == "us"
    assert household.theme == "light"
    assert household.goals == ["save_time", "budget"]
    assert household.meals == ["lunch", "dinner"]
    assert household.snacks == 2
    assert household.diet == [{"name": "Low sodium", "firm": False, "custom": False}]
    assert household.dislikes == ["Cilantro", "Mushy peas"]
    assert household.cuisines == ["Mexican", "Thai"]
    assert household.cuisine_notes == "Spicy is fine."
    assert household.cook_days == [6, 2]
    assert household.effort == "medium"
    assert household.repeat_tolerance == "high"
    assert household.leftovers is True
    assert household.onboarding_step == ONBOARDING_DONE
    assert household.onboarding_completed_at is not None

    you, sam = household.members.all()
    assert (you.name, you.is_owner, you.portion_size) == ("You", True, Decimal("1.00"))
    assert (sam.name, sam.is_owner, sam.portion_size) == ("Sam", False, Decimal("0.50"))
    assert sam.diet == [{"name": "Vegetarian", "firm": True, "custom": False}]
    assert sam.allergens == [{"name": "Peanut", "custom": False}]
    assert sam.dislikes == ["Olives"]


@pytest.mark.django_db
def test_unanswered_differs_from_explicit_none():
    household = create_account(full_answers(), "a@example.com", PASSWORD).household
    you, sam = household.members.all()
    # "None known" at household level is stored as an empty list.
    assert household.allergens == []
    # Never answered stays null.
    assert you.allergens is None
    assert you.diet is None

    blank = make_household("b@example.com")
    assert blank.allergens is None
    assert blank.goals is None
    assert blank.cook_days is None
    assert blank.effort == ""
    assert blank.leftovers is None


@pytest.mark.django_db
def test_partial_onboarding_keeps_the_first_unfinished_step():
    answers = full_answers(completed_steps=["household", "people"])
    household = create_account(answers, "c@example.com", PASSWORD).household
    assert household.onboarding_step == Step.GOALS
    assert household.onboarding_completed_at is None


@pytest.mark.django_db
def test_create_account_rejects_taken_email_in_any_case():
    create_account(OnboardingAnswers(), "cook@example.com", PASSWORD)
    with pytest.raises(ValidationError) as error:
        create_account(OnboardingAnswers(), "COOK@example.com", PASSWORD)
    assert "email" in error.value.message_dict
    assert get_user_model().objects.count() == 1
    assert Household.objects.count() == 1


@pytest.mark.django_db
def test_create_account_rejects_weak_password():
    with pytest.raises(ValidationError):
        create_account(OnboardingAnswers(), "cook@example.com", "123")
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
def test_create_account_is_all_or_nothing(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("member insert failed")

    monkeypatch.setattr(HouseholdMember.objects, "bulk_create", boom)
    with pytest.raises(RuntimeError):
        create_account(OnboardingAnswers(), "cook@example.com", PASSWORD)
    assert not get_user_model().objects.exists()
    assert not Household.objects.exists()


# --- Database constraints --------------------------------------------------------------------


@pytest.mark.django_db
def test_one_owner_profile_per_household():
    household = make_household("cook@example.com")
    with pytest.raises(IntegrityError), transaction.atomic():
        HouseholdMember.objects.create(household=household, name="Other", is_owner=True)
    # Non-owner profiles are fine.
    HouseholdMember.objects.create(household=household, name="Guest")
    assert household.members.filter(is_owner=True).count() == 1


@pytest.mark.django_db
def test_one_household_per_owner():
    household = make_household("cook@example.com")
    with pytest.raises(IntegrityError), transaction.atomic():
        Household.objects.create(owner=household.owner)


@pytest.mark.django_db
def test_portion_size_must_be_positive():
    household = make_household("cook@example.com")
    with pytest.raises(IntegrityError), transaction.atomic():
        HouseholdMember.objects.create(household=household, name="Zero", portion_size=0)


@pytest.mark.django_db
def test_snack_count_capped_in_the_database():
    household = make_household("cook@example.com")
    household.snacks = 4
    with pytest.raises(IntegrityError), transaction.atomic():
        household.save()


@pytest.mark.django_db
def test_email_still_unique_ignoring_case_with_allauth():
    make_household("cook@example.com")
    User = get_user_model()
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user(username="other", email="Cook@Example.com", password="x")


# --- Scoping ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_household_from_the_signed_in_owner():
    household = make_household("cook@example.com")
    request = RequestFactory().get("/")
    request.user = household.owner
    assert get_household(request) == household


@pytest.mark.django_db
def test_cross_household_read_is_404():
    mine = make_household("me@example.com")
    theirs = make_household("them@example.com")
    their_member = theirs.members.get()

    assert get_for_household_or_404(HouseholdMember, mine, pk=mine.members.get().pk)
    with pytest.raises(Http404):
        get_for_household_or_404(HouseholdMember, mine, pk=their_member.pk)
    with pytest.raises(Http404):
        get_for_household_or_404(HouseholdMember.objects.all(), mine, pk=their_member.pk)


@pytest.mark.django_db
def test_cross_household_write_is_denied():
    mine = make_household("me@example.com")
    theirs = make_household("them@example.com")
    their_member = theirs.members.get()

    def rename(household, member_id, name):
        member = get_for_household_or_404(HouseholdMember, household, pk=member_id)
        member.name = name
        member.save(update_fields=["name"])

    with pytest.raises(Http404):
        rename(mine, their_member.pk, "Hacked")
    their_member.refresh_from_db()
    assert their_member.name == "You"


@pytest.mark.django_db
def test_nested_lookup_path():
    mine = make_household("me@example.com")
    theirs = make_household("them@example.com")
    # `via` names the lookup path to the household, here for a nested relation.
    member = mine.members.get()
    assert (
        get_for_household_or_404(HouseholdMember, mine.owner, via="household__owner", pk=member.pk)
        == member
    )
    with pytest.raises(Http404):
        get_for_household_or_404(
            HouseholdMember, mine.owner, via="household__owner", pk=theirs.members.get().pk
        )


# --- check_revision --------------------------------------------------------------------------


class Revisioned(models.Model):
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = "accounts"
        managed = False

    def __str__(self):
        return f"Revisioned {self.pk}"


@pytest.fixture
def revisioned(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock(), connection.schema_editor() as editor:
        editor.create_model(Revisioned)
    yield Revisioned
    with django_db_blocker.unblock(), connection.schema_editor() as editor:
        editor.delete_model(Revisioned)


@pytest.mark.django_db
def test_check_revision_accepts_current_and_rejects_stale(revisioned):
    obj = revisioned.objects.create(revision=3)
    with transaction.atomic():
        check_revision(obj, 3)
        check_revision(obj, "3")
        for stale in (2, 4, "x", None):
            with pytest.raises(StaleRevision):
                check_revision(obj, stale)


@pytest.mark.django_db
def test_check_revision_reads_the_saved_row(revisioned):
    obj = revisioned.objects.create(revision=1)
    revisioned.objects.filter(pk=obj.pk).update(revision=2)  # another writer landed
    with transaction.atomic(), pytest.raises(StaleRevision):
        check_revision(obj, obj.revision)


@pytest.mark.django_db(transaction=True)
def test_check_revision_needs_a_transaction(revisioned):
    obj = revisioned.objects.create()
    with pytest.raises(RuntimeError):
        check_revision(obj, 0)


@pytest.mark.django_db
def test_scoped_lookup_rejects_missing_household_and_bad_ids():
    mine = make_household("me@example.com")
    with pytest.raises(Http404):
        get_for_household_or_404(HouseholdMember, None, pk=mine.members.get().pk)
    with pytest.raises(Http404):
        get_for_household_or_404(HouseholdMember, mine, pk="abc")
