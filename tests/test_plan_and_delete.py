"""Settings Plan section and Delete account (#70u)."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client

from accounts.account_views import callie_percent, callie_words, household_phrase
from accounts.models import Household
from accounts.services import create_account
from ai.limits import week_start
from ai.models import GenerationRun, RunKind, RunState
from catalog.models import Equipment
from tests.test_settings import PASSWORD, answers

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture(autouse=True)
def clear_rate_limits():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def equipment():
    return Equipment.objects.create(slug="oven", name="Oven")


@pytest.fixture
def user(equipment):
    return create_account(answers(), "jaden@example.com", PASSWORD, name="Jaden")


@pytest.fixture
def other(equipment):
    return create_account(answers(household_name="Others"), "other@example.com", PASSWORD)


@pytest.fixture
def client(user):
    client = Client()
    client.force_login(user)
    return client


def run(household, kind, cost="0", state=RunState.READY):
    return GenerationRun.objects.create(
        household=household,
        kind=kind,
        state=state,
        week_start=week_start(household),
        cost=Decimal(cost),
    )


# --- Plan and usage ---------------------------------------------------------------------------


def test_settings_shows_this_weeks_usage(client, user, other):
    home = user.household
    run(home, RunKind.NEW_PLAN)
    run(home, RunKind.ROTATION)
    run(home, RunKind.AGENT_TURN, cost="0.70")  # 35% of the $2.00 budget
    run(other.household, RunKind.NEW_PLAN)
    run(other.household, RunKind.AGENT_TURN, cost="1.90")

    html = client.get("/settings/").content.decode()

    assert "Plan and usage" in html
    assert "2 of 5 used" in html
    assert 'style="width: 40%"' in html
    assert "About a third used" in html
    assert 'aria-valuenow="35"' in html
    assert "$" not in html.split("Callie this week")[1].split("</li>")[0]
    assert 'href="/settings/plan/"' in html
    assert 'href="/settings/delete/"' in html


def test_plan_page_shows_the_plan_and_usage(client, user):
    run(user.household, RunKind.NEW_PLAN)
    response = client.get("/settings/plan/")
    html = response.content.decode()
    assert response.status_code == 200
    assert "$20/month. Free while Callie is in testing. Nobody is charged." in html
    assert "5 new plans a week" in html
    assert "1 of 5 used" in html
    assert "None used" in html


def test_plan_pages_need_login():
    for url in ["/settings/plan/", "/settings/delete/"]:
        response = Client().get(url)
        assert response.status_code == 302
        assert "/login/" in response.url


@pytest.mark.parametrize(
    ("percent", "words"),
    [
        (0, "None used"),
        (10, "A little used"),
        (35, "About a third used"),
        (50, "About half used"),
        (70, "About two thirds used"),
        (95, "Almost all used"),
        (100, "All used"),
    ],
)
def test_callie_meter_words(percent, words):
    assert callie_words(percent) == words


@pytest.mark.parametrize(
    ("left", "percent", "words"),
    [
        ("2.00", 0, "None used"),
        ("1.995", 1, "A little used"),  # half a cent spent isn't "None used"
        ("1.00", 50, "About half used"),
        ("0.005", 99, "Almost all used"),  # chat still works, so not "All used"
        ("0", 100, "All used"),
    ],
)
def test_callie_meter_edges(left, percent, words):
    assert callie_percent(Decimal("2.00"), Decimal(left)) == percent
    assert callie_words(percent) == words


@pytest.mark.parametrize(
    ("cost", "words"), [("0.005", "A little used"), ("1.995", "Almost all used")]
)
def test_plan_page_meter_near_the_edges(client, user, settings, cost, words):
    settings.AI_WEEKLY_BUDGET_USD = "2.00"
    run(user.household, RunKind.AGENT_TURN, cost=cost)
    assert words in client.get("/settings/plan/").content.decode()


def test_household_phrase(user):
    home = user.household
    assert household_phrase(home) == "the Watsons household"
    home.name = ""
    assert household_phrase(home) == "your household"


# --- Delete account ---------------------------------------------------------------------------


def test_delete_page_lists_what_goes_and_deletes_nothing(client, user):
    response = client.get("/settings/delete/")
    html = response.content.decode()
    assert response.status_code == 200
    assert "This permanently deletes the Watsons household and everything in it:" in html
    assert "Connected agents and sessions. Access is revoked." in html
    assert "Starter recipes stay for everyone else." in html
    assert 'name="password"' in html
    assert User.objects.filter(pk=user.pk).exists()


@pytest.mark.parametrize("password", ["", "wrong-password-1"])
def test_delete_needs_the_password(client, user, password):
    response = client.post("/settings/delete/", {"password": password})
    assert response.status_code == 400
    assert User.objects.filter(pk=user.pk).exists()
    assert Household.objects.filter(owner=user).exists()


def test_delete_with_password_removes_only_this_account(client, user, other):
    home_pk = user.household.pk
    response = client.post("/settings/delete/", {"password": PASSWORD}, follow=True)

    assert response.redirect_chain[0] == ("/", 302)
    assert "Your account is deleted." in [str(m) for m in response.context["messages"]]
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Household.objects.filter(pk=home_pk).exists()
    assert User.objects.filter(pk=other.pk).exists()
    assert Household.objects.filter(owner=other).exists()
    # Signed out: Settings now asks to log in.
    assert "/login/" in client.get("/settings/").url


def test_delete_is_post_only_and_needs_csrf(user):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    assert client.get("/settings/delete/", {"password": PASSWORD}).status_code == 200
    assert client.post("/settings/delete/", {"password": PASSWORD}).status_code == 403
    signed_in = Client()
    signed_in.force_login(user)
    assert signed_in.put("/settings/delete/").status_code == 405
    assert User.objects.filter(pk=user.pk).exists()


def test_delete_stops_after_too_many_tries(client, user):
    for _ in range(10):
        client.post("/settings/delete/", {"password": "wrong-password-1"})
    response = client.post("/settings/delete/", {"password": PASSWORD})
    assert response.status_code == 429
    assert User.objects.filter(pk=user.pk).exists()
