"""Join, login, logout, reset, rate limits, and theme in the layout (#5)."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.urls import reverse

from accounts.models import Household
from accounts.onboarding import SESSION_KEY, OnboardingAnswers, Step
from accounts.services import create_account

PASSWORD = "plum-kettle-49"
EMAIL = "cook@example.com"


@pytest.fixture(autouse=True)
def clear_rate_limits(db):
    # allauth keeps rate-limit counters in the cache, which is database-backed (#47).
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def user(db):
    return create_account(OnboardingAnswers(), EMAIL, PASSWORD)


def seed_onboarding(client, **answers):
    session = client.session
    OnboardingAnswers(**answers).to_session(session)
    session.save()


def seed_reviewed(client, **answers):
    """Answers with every step through Review done, as when /join/ opens."""
    seed_onboarding(client, completed_steps=[s.value for s in Step if s != Step.ACCOUNT], **answers)


def join_data(**overrides):
    return {"name": "Ana", "email": EMAIL, "password": PASSWORD, **overrides}


# --- URLs ------------------------------------------------------------------------------------


def test_assignment_page_names():
    assert reverse("account_signup") == "/join/"
    assert reverse("account_login") == "/login/"
    assert reverse("account_logout") == "/logout/"


@pytest.mark.django_db
def test_allauth_signup_sends_people_to_join(client):
    response = client.get("/accounts/signup/")
    assert response.status_code == 302
    assert response.url == "/join/"


# --- Join ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_join_creates_account_and_household_from_session(client):
    seed_onboarding(
        client,
        household_name="Rivera home",
        units="us",
        people=[{"name": "You"}, {"name": "Sam", "portion_size": "1.5"}],
        allergens=[],
        completed_steps=[s.value for s in Step if s != Step.ACCOUNT],
    )
    response = client.post("/join/", join_data())

    assert response.status_code == 302
    household = Household.objects.get(owner__email=EMAIL)
    assert household.name == "Rivera home"
    assert household.units == "us"
    assert household.allergens == []
    assert [m.name for m in household.members.all()] == ["You", "Sam"]
    assert household.members.get(is_owner=True).name == "You"
    assert household.onboarding_step == "done"
    # Signed in, and the onboarding answers left the session.
    assert client.session.get("_auth_user_id") == str(household.owner.pk)
    assert SESSION_KEY not in client.session


@pytest.mark.django_db
def test_join_with_default_answers_uses_defaults(client):
    seed_reviewed(client)
    client.post("/join/", join_data())
    household = Household.objects.get(owner__email=EMAIL)
    assert household.onboarding_step == "done"
    assert household.members.get().is_owner


@pytest.mark.django_db
def test_double_submitted_join_makes_one_account(client):
    seed_reviewed(client)
    first = client.post("/join/", join_data())
    second = client.post("/join/", join_data())
    assert first.status_code == second.status_code == 302
    assert get_user_model().objects.count() == 1
    assert Household.objects.count() == 1


@pytest.mark.django_db
def test_join_with_a_taken_email_shows_a_field_error(client, user):
    seed_reviewed(client)
    response = client.post("/join/", join_data(email="COOK@example.com"))
    assert response.status_code == 200
    assert "email" in response.context["form"].errors
    assert get_user_model().objects.count() == 1


@pytest.mark.django_db
def test_join_rejects_a_weak_password(client):
    seed_reviewed(client)
    response = client.post("/join/", join_data(password="123"))
    assert response.status_code == 200
    assert "password" in response.context["form"].errors
    assert not get_user_model().objects.exists()


@pytest.mark.django_db
def test_join_keeps_other_answers_after_an_error(client):
    seed_reviewed(client)
    response = client.post("/join/", join_data(password="123"))
    form = response.context["form"]
    assert form["email"].value() == EMAIL
    assert form["name"].value() == "Ana"


# --- Login -----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_login_with_email_in_any_case(client, user):
    response = client.post("/login/", {"login": "COOK@Example.com", "password": PASSWORD})
    assert response.status_code == 302
    assert client.session.get("_auth_user_id") == str(user.pk)


@pytest.mark.django_db
def test_login_honors_a_local_next_path(client, user):
    response = client.post(
        "/login/?next=/shopping/", {"login": EMAIL, "password": PASSWORD, "next": "/shopping/"}
    )
    assert response.url == "/shopping/"


@pytest.mark.parametrize(
    "unsafe",
    [
        "https://evil.example.com/",
        "//evil.example.com/",
        "http://testserver/planner/",
        "javascript:alert(1)",
    ],
)
@pytest.mark.django_db
def test_login_ignores_unsafe_next(client, user, unsafe):
    response = client.post("/login/", {"login": EMAIL, "password": PASSWORD, "next": unsafe})
    assert response.status_code == 302
    assert response.url == "/"


@pytest.mark.django_db
def test_login_errors_do_not_reveal_which_part_was_wrong(client, user):
    unknown = client.post("/login/", {"login": "nobody@example.com", "password": PASSWORD})
    wrong = client.post("/login/", {"login": EMAIL, "password": "not-it-123"})
    assert unknown.context["form"].non_field_errors() == wrong.context["form"].non_field_errors()


@pytest.mark.django_db
def test_failed_logins_are_rate_limited(client, user):
    for _ in range(5):
        client.post("/login/", {"login": EMAIL, "password": "not-it-123"})
    # Even the right password is refused until the window passes.
    response = client.post("/login/", {"login": EMAIL, "password": PASSWORD})
    assert "_auth_user_id" not in client.session
    assert "Too many failed login attempts" in str(response.context["form"].non_field_errors())


# --- Logout ----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_logout_needs_post(client, user):
    client.force_login(user)
    response = client.get("/logout/")
    assert response.status_code == 200
    assert "_auth_user_id" in client.session

    response = client.post("/logout/")
    assert response.status_code == 302
    assert response.url == "/"
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_logout_is_csrf_protected(user):
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    assert client.post("/logout/").status_code == 403
    assert "_auth_user_id" in client.session


# --- Password reset --------------------------------------------------------------------------


def reset_link():
    return re.search(r"https?://[^/]+(/accounts/password/reset/key/\S+/)", mail.outbox[-1].body)[1]


@pytest.mark.django_db
def test_reset_sends_a_single_use_link(client, user):
    response = client.post("/accounts/password/reset/", {"email": EMAIL})
    assert response.status_code == 302
    assert len(mail.outbox) == 1

    link = reset_link()
    form_url = client.get(link).url
    response = client.post(form_url, {"password1": "new-plum-77", "password2": "new-plum-77"})
    assert response.status_code == 302
    assert client.get(response.url, follow=True).request["PATH_INFO"] == "/login/"
    user.refresh_from_db()
    assert user.check_password("new-plum-77")

    # Used once: the link now shows "Reset link expired".
    expired = client.get(link, follow=True)
    assert expired.context["token_fail"] is True
    assert b"Reset link expired" in expired.content


@pytest.mark.django_db
def test_reset_response_is_the_same_for_unknown_emails(client, user):
    known = client.post("/accounts/password/reset/", {"email": EMAIL})
    unknown = client.post("/accounts/password/reset/", {"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 302
    assert known.url == unknown.url


@pytest.mark.django_db
def test_reset_requests_are_rate_limited(client, user):
    codes = [
        client.post("/accounts/password/reset/", {"email": EMAIL}).status_code for _ in range(6)
    ]
    assert codes == [302] * 5 + [429]
    assert len(mail.outbox) == 5


# --- Theme and units in the layout -----------------------------------------------------------


@pytest.mark.django_db
def test_visitors_get_the_light_theme(client):
    response = client.get("/login/")
    assert response.context["theme"] == "light"
    assert response.context["display_units"] == "metric"
    assert b'data-bs-theme="light"' in response.content


@pytest.mark.django_db
def test_stored_theme_and_units_apply_to_the_layout(client, user):
    Household.objects.filter(owner=user).update(theme="dark", units="us")
    client.force_login(user)
    response = client.get("/logout/")
    assert response.context["theme"] == "dark"
    assert response.context["display_units"] == "us"
    assert b'data-bs-theme="dark"' in response.content


def test_allauth_email_page_is_closed(client, user):
    client.force_login(user)
    assert client.get("/accounts/email/").status_code == 404
    response = client.post("/accounts/email/", {"email": "other@example.com", "action_add": ""})
    assert response.status_code == 404


def test_join_is_rate_limited(client, db):
    codes = [
        client.post(reverse("account_signup"), join_data(email=f"c{i}@example.com")).status_code
        for i in range(21)
    ]
    assert codes[-1] == 429
    assert 429 not in codes[:20]
