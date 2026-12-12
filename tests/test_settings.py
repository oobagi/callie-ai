"""Settings (#58): every section saves with onboarding's rules, scoped to the household."""

import datetime
import re
from decimal import Decimal

import pytest
from allauth.account.forms import ResetPasswordForm
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client

from accounts import services
from accounts.models import Household, HouseholdMember
from accounts.onboarding import OnboardingAnswers, Step
from accounts.services import create_account, household_answers, save_settings
from catalog.models import Equipment, OwnedEquipment
from planning.models import ChangeSource, PlanTemplate, TemplateMeal
from planning.services.edits import Actor
from planning.services.placement import apply_placement, preview_placement
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from rotation.models import Rotation, RotationEntry
from tests.helpers import SAMPLE_SUNDAY, sample_plan

PASSWORD = "plum-kettle-49"
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clear_rate_limits():
    cache.clear()
    yield
    cache.clear()


def answers(**overrides):
    data = {
        "household_name": "The Watsons",
        "timezone": "America/Chicago",
        "units": "us",
        "people": [
            {"name": "Jaden", "portion_size": "1"},
            {"name": "Ava", "portion_size": "0.75", "allergens": [{"name": "Shellfish"}]},
        ],
        "goals": ["save_time"],
        "meals": ["breakfast", "lunch", "dinner"],
        "snacks": 1,
        "diet": [{"name": "Halal", "firm": True}, {"name": "Low-carb", "firm": False}],
        "allergens": [{"name": "Peanuts"}],
        "dislikes": ["Olives", "Beets"],
        "cuisines": ["Japanese", "Korean", "Mexican"],
        "cook_days": [6],
        "effort": "medium",
        "repeat_tolerance": "medium",
        "leftovers": True,
        "equipment": ["oven"],
        "completed_steps": [s.value for s in Step if s is not Step.ACCOUNT],
    }
    data.update(overrides)
    return OnboardingAnswers.model_validate(data)


@pytest.fixture
def equipment():
    return [
        Equipment.objects.create(slug="oven", name="Oven"),
        Equipment.objects.create(slug="stovetop", name="Stovetop"),
        Equipment.objects.create(slug="air-fryer", name="Air fryer"),
    ]


@pytest.fixture
def user(equipment):
    return create_account(answers(), "jaden@example.com", PASSWORD, name="Jaden")


@pytest.fixture
def household(user):
    return user.household


@pytest.fixture
def ava(household):
    return household.members.get(name="Ava")


@pytest.fixture
def client(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def other(equipment):
    """Another household, with a person of its own."""
    return create_account(answers(household_name="Others"), "other@example.com", PASSWORD)


def saved(household):
    return household_answers(Household.objects.get(pk=household.pk))[0]


def toasts(response):
    return [str(m) for m in response.context["messages"]] if response.context else []


# --- Overview and access ----------------------------------------------------------------------


def test_settings_needs_login():
    response = Client().get("/settings/")
    assert response.status_code == 302
    assert response["Location"].startswith("/login/")


def test_overview_shows_current_values(client, ava):
    html = client.get("/settings/").content.decode()
    for text in [
        "The Watsons household",
        "Central",
        "US (cups, oz, lb)",
        "Portion · ¾ serving",
        "Halal, Low-carb",
        "Peanuts",
        "2 foods",
        "3 picked",
        "1 item",
        "Sun",
        "Medium",
        "Save time",
        "3 meals, 1 snack",
        "A few times a week",
        "jaden@example.com",
    ]:
        assert text in html, text
    assert f'href="/settings/people/{ava.pk}/"' in html
    assert "America/Chicago" not in html
    assert "Portion sizes" not in html


def test_time_zones_have_everyday_names(client, user):
    from accounts.views import timezone_name

    assert timezone_name("America/Chicago") == "Central"
    assert timezone_name("Europe/London") == "London"
    assert timezone_name("America/Argentina/Buenos_Aires") == "Buenos Aires"
    html = client.get("/settings/household/").content.decode()
    assert '<option value="America/Chicago" selected>Central Time (US)</option>' in html
    assert '<option value="Europe/London">Europe/London</option>' in html


def test_people_page_offers_remove_for_everyone_but_you(client, user, ava):
    html = client.get("/settings/people/").content.decode()
    assert f'data-bs-target="#remove-person-{ava.pk}"' in html
    assert f'action="/settings/people/{ava.pk}/remove/"' in html
    owner = user.household.members.exclude(pk=ava.pk).get()
    assert f"#remove-person-{owner.pk}" not in html


def test_user_text_is_escaped(client, household):
    household.members.filter(name="Ava").update(name="<b>Ava</b>")
    for url in ["/settings/", "/settings/people/"]:
        html = client.get(url).content.decode()
        assert "<b>Ava</b>" not in html
        assert "&lt;b&gt;Ava&lt;/b&gt;" in html


@pytest.mark.parametrize("method", ["get", "post"])
def test_another_households_person_is_404(client, other, method):
    theirs = other.household.members.get(name="Ava")
    url = f"/settings/people/{theirs.pk}/"
    response = getattr(client, method)(url, {"name": "Taken", "portion": "1"})
    assert response.status_code == 404
    assert client.post(f"{url}remove/").status_code == 404
    theirs.refresh_from_db()
    assert theirs.name == "Ava"


def test_unknown_section_is_404(client):
    assert client.get("/settings/nope/").status_code == 404


def test_posts_need_csrf(user):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    assert client.post("/settings/theme/", {"theme": "dark"}).status_code == 403
    assert client.post("/settings/household/", {"timezone": "UTC"}).status_code == 403


# --- Household, units, theme, timezone --------------------------------------------------------


def test_household_saves_and_says_so(client, household):
    response = client.post(
        "/settings/household/",
        {"household_name": "Rivera home", "timezone": "Europe/Paris", "units": "metric"},
        follow=True,
    )
    assert response.redirect_chain == [("/settings/", 302)]
    assert "Household saved" in toasts(response)
    a = saved(household)
    assert (a.household_name, a.timezone, a.units) == ("Rivera home", "Europe/Paris", "metric")


def test_settings_show_a_renamed_household_and_are_never_cached(client, household):
    client.post(
        "/settings/household/",
        {"household_name": "Rivera home", "timezone": "UTC", "units": "metric"},
    )
    response = client.get("/settings/")
    html = response.content.decode()
    assert "Rivera home household" in html  # the account menu
    assert "The Watsons" not in html
    # No-store keeps the browser's Back from showing the page as it was before the save (#232).
    assert "no-store" in response["Cache-Control"]
    assert "no-store" in client.get("/settings/household/")["Cache-Control"]


@pytest.mark.parametrize(
    "section,data",
    [
        ("household", {"household_name": "Rivera home", "timezone": "UTC", "units": "us"}),
        ("goals", {"goals": ["save_time"]}),
        ("meals", {"meals": ["dinner"], "snacks": "0"}),
        ("diet", {"diet": ["Halal"], "strict-Halal": "must"}),
        ("allergens", {"allergens-everyone": ["Peanuts"]}),
        ("dislikes", {"dislikes": ["Olives"]}),
        ("cuisines", {"cuisines": ["Thai"]}),
        ("equipment", {"equipment": ["oven"]}),
        ("cook-days", {"cook_days": ["2"]}),
        ("effort", {"effort": "low"}),
        ("repetition", {"repeat_tolerance": "low"}),
    ],
)
def test_each_save_says_so_and_returns_to_settings(client, section, data):
    response = client.post(f"/settings/{section}/", data, follow=True)
    assert response.redirect_chain == [("/settings/", 302)]
    assert any(t.endswith("saved") for t in toasts(response)), toasts(response)


def test_household_rejects_a_bad_timezone_and_keeps_the_rest(client, household):
    response = client.post(
        "/settings/household/",
        {"household_name": "Rivera home", "timezone": "Mars/Base", "units": "metric"},
    )
    assert response.status_code == 400
    assert "Choose a valid time zone." in response.content.decode()
    assert "Couldn't save. Check Time zone." in toasts(response)
    assert 'value="Rivera home"' in response.content.decode()
    assert saved(household).household_name == "The Watsons"


def test_units_switch_the_display(client):
    assert client.get("/settings/").context["display_units"] == "us"
    client.post(
        "/settings/household/",
        {"household_name": "x", "timezone": "UTC", "units": "metric"},
    )
    assert client.get("/settings/").context["display_units"] == "metric"


def test_theme_toggle_saves_on_the_household(client, household):
    response = client.post("/settings/theme/", {"theme": "dark", "next": "/recipes/"})
    assert response["Location"] == "/recipes/"
    household.refresh_from_db()
    assert household.theme == "dark"
    html = client.get("/settings/").content.decode()
    assert 'data-bs-theme="dark"' in html
    assert 'role="switch" aria-checked="true"' in html
    # The account menu offers the other theme.
    assert "Light mode" in html


def test_theme_rejects_bad_values_and_outside_redirects(client, household):
    assert client.post("/settings/theme/", {"theme": "purple"}).status_code == 404
    assert client.get("/settings/theme/").status_code == 405
    response = client.post("/settings/theme/", {"theme": "dark", "next": "https://evil.test/"})
    assert response["Location"] == "/settings/"


def test_timezone_change_keeps_placed_dates(client):
    sp = sample_plan()
    client.force_login(sp.household.owner)
    before = (sp.plan.start_date, list(sp.plan.meals.values_list("pk", "date")))
    response = client.post(
        "/settings/household/",
        {"household_name": "Sample household", "timezone": "Asia/Tokyo", "units": "metric"},
    )
    assert response.status_code == 302
    sp.plan.refresh_from_db()
    assert sp.household.__class__.objects.get(pk=sp.household.pk).timezone == "Asia/Tokyo"
    assert (sp.plan.start_date, list(sp.plan.meals.values_list("pk", "date"))) == before


# --- Food ---------------------------------------------------------------------------------------


def test_diet_saves_strictness(client, household):
    response = client.post(
        "/settings/diet/",
        {"diet": ["Halal", "Kosher"], "strict-Halal": "prefer", "strict-Kosher": "must"},
    )
    assert response.status_code == 302
    assert [(e.name, e.firm) for e in saved(household).diet] == [
        ("Halal", False),
        ("Kosher", True),
    ]


def test_diet_add_your_own_shows_it_without_saving(client, household):
    response = client.post(
        "/settings/diet/", {"diet": ["Halal"], "diet_new": "Keto", "action": "add-diet"}
    )
    assert response.status_code == 200
    assert 'value="Keto"' in response.content.decode()
    assert [e.name for e in saved(household).diet] == ["Halal", "Low-carb"]


def test_diet_page_lists_saved_musts_for_the_remove_check(client):
    html = client.get("/settings/diet/").content.decode()
    assert '<script id="firm-diets" type="application/json">["Halal"]</script>' in html


def test_new_exclusion_saves_for_household_and_person(client, household, ava):
    response = client.post(
        "/settings/allergens/",
        {
            "allergens-everyone": ["Peanuts", "Sesame"],
            "allergens-p1": ["Shellfish", "Fish"],
        },
    )
    assert response.status_code == 302
    a = saved(household)
    assert [e.name for e in a.allergens] == ["Peanuts", "Sesame"]
    assert [e.name for e in a.people[1].allergens] == ["Shellfish", "Fish"]
    ava.refresh_from_db()
    assert ava.allergens == [
        {"name": "Shellfish", "custom": False},
        {"name": "Fish", "custom": False},
    ]


def test_allergens_need_an_answer_like_onboarding(client, household):
    response = client.post("/settings/allergens/", {"none-p0": "1", "allergens-p0": ["Fish"]})
    assert response.status_code == 400
    html = response.content.decode()
    assert "Pick what everyone avoids, or No allergies." in html
    assert "Pick No allergies or choose allergens, not both." in html
    assert [e.name for e in saved(household).allergens] == ["Peanuts"]


def test_allergens_page_previews_what_callie_never_uses(client):
    html = client.get("/settings/allergens/").content.decode()
    assert "Callie will never use" in html
    assert "Halal, Peanuts, Shellfish" in html


def test_dislikes_cuisines_goals_and_repetition(client, household):
    assert (
        client.post("/settings/dislikes/", {"dislikes": ["Olives", "Raisins"]}).status_code == 302
    )
    assert (
        client.post(
            "/settings/cuisines/", {"cuisines": ["Thai"], "cuisine_notes": "Not too spicy."}
        ).status_code
        == 302
    )
    assert client.post("/settings/goals/", {}).status_code == 302
    assert client.post("/settings/repetition/", {"repeat_tolerance": "low"}).status_code == 302
    a = saved(household)
    assert a.dislikes == ["Olives", "Raisins"]
    assert (a.cuisines, a.cuisine_notes) == (["Thai"], "Not too spicy.")
    assert a.goals == []  # an explicit none, not unanswered
    assert (a.repeat_tolerance, a.leftovers) == ("low", False)


def test_cuisine_notes_are_capped(client, household):
    response = client.post(
        "/settings/cuisines/", {"cuisines": ["Thai"], "cuisine_notes": "x" * 501}
    )
    assert response.status_code == 400
    assert saved(household).cuisines == ["Japanese", "Korean", "Mexican"]


# --- Cooking and planning -----------------------------------------------------------------------


def test_meals_need_one_and_snacks_stay_in_bounds(client, household):
    assert client.post("/settings/meals/", {"snacks": "1"}).status_code == 400
    assert client.post("/settings/meals/", {"meals": ["dinner"], "snacks": "4"}).status_code == 400
    assert client.post("/settings/meals/", {"meals": ["dinner"], "snacks": "3"}).status_code == 302
    a = saved(household)
    assert ([str(m) for m in a.meals], a.snacks) == (["dinner"], 3)


def test_each_cooking_page_keeps_the_others(client, household):
    assert (
        client.post(
            "/settings/equipment/", {"equipment": ["stovetop", "air-fryer", "nope"]}
        ).status_code
        == 302
    )
    owned = OwnedEquipment.objects.filter(household=household)
    assert sorted(owned.values_list("equipment__slug", flat=True)) == ["air-fryer", "stovetop"]
    a = saved(household)
    assert (a.cook_days, a.effort) == ([6], "medium")

    assert client.post("/settings/cook-days/", {}).status_code == 400
    assert client.post("/settings/cook-days/", {"cook_days": ["0", "3"]}).status_code == 302
    assert client.post("/settings/effort/", {"effort": "extreme"}).status_code == 400
    assert client.post("/settings/effort/", {"effort": "high"}).status_code == 302
    a = saved(household)
    assert (a.cook_days, a.effort, sorted(a.equipment)) == (
        [0, 3],
        "high",
        ["air-fryer", "stovetop"],
    )


@pytest.fixture
def new_client(equipment):
    """A login whose household never answered the cooking questions (#233)."""
    user = create_account(OnboardingAnswers(), "new@example.com", PASSWORD)
    client = Client()
    client.force_login(user)
    return client, user.household


def test_each_cooking_page_saves_alone_when_the_others_were_never_set(new_client):
    client, household = new_client
    assert (saved(household).cook_days, saved(household).effort) == (None, None)

    response = client.post("/settings/equipment/", {"equipment": ["oven"]}, follow=True)
    assert response.redirect_chain == [("/settings/", 302)]
    assert toasts(response) == ["Equipment saved"]
    a = saved(household)
    assert (a.equipment, a.cook_days, a.effort) == (["oven"], None, None)

    assert client.post("/settings/effort/", {"effort": "high"}).status_code == 302
    a = saved(household)
    assert (a.cook_days, a.effort) == (None, "high")

    assert client.post("/settings/cook-days/", {"cook_days": ["1", "4"]}).status_code == 302
    a = saved(household)
    assert (a.equipment, a.cook_days, a.effort) == (["oven"], [1, 4], "high")


def test_a_cooking_page_still_checks_its_own_answer(new_client):
    client, household = new_client
    response = client.post("/settings/cook-days/", {})
    assert response.status_code == 400
    assert toasts(response) == ["Couldn't save. Check Cook days."]
    response = client.post("/settings/effort/", {"effort": "extreme"})
    assert toasts(response) == ["Couldn't save. Check Effort."]
    assert (saved(household).cook_days, saved(household).effort) == (None, None)


# --- People -------------------------------------------------------------------------------------


def test_portions_save_together(client, household):
    response = client.post("/settings/people/", {"portion-0": "1½", "portion-1": "1"}, follow=True)
    assert response.redirect_chain == [("/settings/#group-people", 302)]
    assert "Portions saved" in toasts(response)
    assert [p.portion_size for p in saved(household).people] == [Decimal("1.5"), Decimal("1")]


def test_a_bad_portion_saves_nothing(client, household):
    response = client.post("/settings/people/", {"portion-0": "2", "portion-1": "9"})
    assert response.status_code == 400
    assert "Use a portion from ¼ to 5." in response.content.decode()
    assert [p.portion_size for p in saved(household).people] == [Decimal("1"), Decimal("0.75")]


def test_portions_page_ignores_posted_names(client, household):
    client.post("/settings/people/", {"portion-0": "1", "portion-1": "1", "name-1": "Hacked"})
    assert [p.name for p in saved(household).people] == ["Jaden", "Ava"]


def test_person_page_saves_their_rules(client, household, ava):
    response = client.post(
        f"/settings/people/{ava.pk}/",
        {
            "name": "Ava Rose",
            "portion": "½",
            "diet": ["Pescatarian"],
            "strict-Pescatarian": "must",
            "allergens": ["Shellfish"],
            "allergen_new": "Kiwi",
            "dislikes": ["Olives"],
        },
        follow=True,
    )
    assert response.redirect_chain == [("/settings/#group-people", 302)]
    assert "Ava Rose saved" in toasts(response)
    ava.refresh_from_db()
    assert (ava.name, ava.portion_size) == ("Ava Rose", Decimal("0.50"))
    assert ava.diet == [{"name": "Pescatarian", "firm": True, "custom": False}]
    assert ava.allergens == [
        {"name": "Shellfish", "custom": False},
        {"name": "Kiwi", "custom": True},
    ]
    assert ava.dislikes == ["Olives"]


def test_person_diets_each_have_a_remove_x(client, ava):
    ava.diet = [{"name": "Vegetarian", "firm": True, "custom": False}]
    ava.save()
    html = client.get(f"/settings/people/{ava.pk}/").content.decode()
    assert 'aria-label="Keep Vegetarian"' in html
    assert "chip--toned-removable" in html
    assert "Tap × on a diet to remove it." in html
    # Unchecking the chip posts no diet, which removes it.
    client.post(f"/settings/people/{ava.pk}/", {"name": "Ava", "portion": "¾", "none": "1"})
    ava.refresh_from_db()
    assert not ava.diet


def test_people_and_logins_are_named_apart(client, user, ava):
    html = client.get("/settings/").content.decode()
    people = html.index("People you cook for")
    logins = html.index("Who can sign in")
    assert people < logins < html.index("group-food")
    assert "No login needed." in html
    assert "Members" not in html
    page = client.get("/settings/people/").content.decode()
    assert "People you cook for" in page and "need a login." in page


def test_person_page_validates_like_onboarding(client, ava):
    response = client.post(f"/settings/people/{ava.pk}/", {"name": "", "portion": "0"})
    assert response.status_code == 400
    html = response.content.decode()
    assert "Enter a name." in html
    assert "Use a portion from ¼ to 5." in html
    response = client.post(
        f"/settings/people/{ava.pk}/",
        {"name": "Ava", "portion": "1", "none": "1", "allergens": ["Fish"]},
    )
    assert response.status_code == 400
    assert "Pick None known or choose allergens, not both." in response.content.decode()
    ava.refresh_from_db()
    assert ava.name == "Ava"


def test_add_person(client, household):
    response = client.post(
        "/settings/people/add/", {"name": "Sam", "portion": "1", "none": "1"}, follow=True
    )
    assert response.redirect_chain == [("/settings/#group-people", 302)]
    assert "Sam added" in toasts(response)
    sam = household.members.get(name="Sam")
    assert (sam.position, sam.allergens, sam.is_owner) == (2, [], False)


def test_up_to_eight_people(client, household):
    for i in range(6):
        HouseholdMember.objects.create(household=household, name=f"P{i}", position=2 + i)
    assert client.get("/settings/people/add/").status_code == 302
    response = client.post("/settings/people/add/", {"name": "Ninth", "portion": "1"})
    assert response.status_code == 400
    assert not household.members.filter(name="Ninth").exists()


def test_remove_person(client, household, ava):
    response = client.post(f"/settings/people/{ava.pk}/remove/", follow=True)
    assert response.redirect_chain == [("/settings/#group-people", 302)]
    assert "Ava removed" in toasts(response)
    assert list(household.members.values_list("name", flat=True)) == ["Jaden"]


def test_owner_profile_cant_be_removed(client, household):
    owner = household.members.get(is_owner=True)
    response = client.post(f"/settings/people/{owner.pk}/remove/", follow=True)
    assert "You can't remove your own profile." in toasts(response)
    assert household.members.filter(pk=owner.pk).exists()
    assert "Remove Jaden" not in client.get(f"/settings/people/{owner.pk}/").content.decode()


def test_remove_needs_post(client, ava):
    assert client.get(f"/settings/people/{ava.pk}/remove/").status_code == 405


def _built_sample(monkeypatch, today):
    """The sample plan with prep and shopping built, seen from `today`."""
    sp = sample_plan()
    rebuild_prep(sp.plan)
    rebuild_shopping(sp.plan)
    monkeypatch.setattr("rotation.services.weeks.household_today", lambda household: today)
    client = Client()
    client.force_login(sp.household.owner)
    return sp, client


def test_removed_person_comes_off_meals_and_prep_shrinks(monkeypatch):
    sp, client = _built_sample(monkeypatch, SAMPLE_SUNDAY)  # plan is current
    lily = sp.members["lily"]
    rice_line = sp.plan.shopping_items.get(ingredient=sp.raw_rice).amount
    assert sp.rice_batch().amount == Decimal(1000)
    client.post(f"/settings/people/{lily.pk}/remove/")
    assert not sp.plan.meals.filter(eaters=lily.pk).exists()
    assert sp.rice_batch().amount == Decimal(900)  # her half serving of 200 g
    assert sp.plan.shopping_items.get(ingredient=sp.raw_rice).amount < rice_line


def test_portion_change_rebuilds_prep_and_shopping(monkeypatch):
    sp, client = _built_sample(monkeypatch, SAMPLE_SUNDAY - datetime.timedelta(days=3))
    rice_line = sp.plan.shopping_items.get(ingredient=sp.raw_rice).amount
    # Lily goes from half a serving to a full one.
    response = client.post(
        "/settings/people/", {"portion-0": "1", "portion-1": "1½", "portion-2": "1"}
    )
    assert response.status_code == 302
    assert sp.rice_batch().amount == Decimal(1100)
    assert sp.plan.shopping_items.get(ingredient=sp.raw_rice).amount > rice_line


def test_ended_plans_keep_their_prep(monkeypatch):
    later = SAMPLE_SUNDAY + datetime.timedelta(days=30)
    sp, client = _built_sample(monkeypatch, later)
    assert sp.plan.end_date < later
    client.post(f"/settings/people/{sp.members['lily'].pk}/remove/")
    assert sp.rice_batch().amount == Decimal(1000)


def test_removing_a_meals_only_eater_changes_nothing(monkeypatch):
    sp, client = _built_sample(monkeypatch, SAMPLE_SUNDAY)
    lily = sp.members["lily"]
    sp.meals["rice_600"].eaters.set([lily])
    rebuild_prep(sp.plan)
    response = client.post(f"/settings/people/{lily.pk}/remove/", follow=True)
    assert "only eater on some meals" in toasts(response)[0]
    assert sp.household.members.filter(pk=lily.pk).exists()


def test_removing_a_saved_plans_only_eater_changes_nothing(monkeypatch):
    # The dated plan has ended, so only the saved plan has Lily as an only eater.
    sp, client = _built_sample(monkeypatch, SAMPLE_SUNDAY + datetime.timedelta(days=30))
    lily = sp.members["lily"]
    meal = sp.template.meals.first()
    meal.eaters.set([lily])
    response = client.post(f"/settings/people/{lily.pk}/remove/", follow=True)
    assert "only eater on some meals" in toasts(response)[0]
    assert sp.household.members.filter(pk=lily.pk).exists()
    assert list(meal.eaters.all()) == [lily]
    # The saved plan still places.
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    later = SAMPLE_SUNDAY + datetime.timedelta(days=63)
    placed = apply_placement(preview_placement(sp.household, sp.template, later), None, me)
    assert placed.meals.filter(eaters=lily).exists()


def test_removing_a_rotation_recipes_only_eater_changes_nothing(monkeypatch):
    sp, client = _built_sample(monkeypatch, SAMPLE_SUNDAY + datetime.timedelta(days=30))
    lily = sp.members["lily"]
    one_day = PlanTemplate.objects.create(household=sp.household, days=1, is_hidden=True)
    meal = TemplateMeal.objects.create(
        template=one_day, recipe_version=sp.meals["rice_600"].recipe_version, day=0, slot="dinner"
    )
    meal.eaters.set([lily])
    rotation = Rotation.objects.create(
        household=sp.household, started_on=SAMPLE_SUNDAY + datetime.timedelta(days=1)
    )
    RotationEntry.objects.create(rotation=rotation, position=0, template=one_day)
    response = client.post(f"/settings/people/{lily.pk}/remove/", follow=True)
    assert "only eater on some meals" in toasts(response)[0]
    assert sp.household.members.filter(pk=lily.pk).exists()


def test_saved_meals_with_other_eaters_or_set_servings_dont_block(monkeypatch):
    sp, client = _built_sample(monkeypatch, SAMPLE_SUNDAY + datetime.timedelta(days=30))
    lily = sp.members["lily"]
    alone, shared = sp.template.meals.all()[:2]
    alone.eaters.set([lily])
    alone.servings_override = Decimal(2)
    alone.save()
    shared.eaters.set([lily, sp.household.members.exclude(pk=lily.pk).first()])
    # An unsaved draft doesn't block either.
    draft = PlanTemplate.objects.create(household=sp.household, days=1, is_draft=True)
    TemplateMeal.objects.create(
        template=draft, recipe_version=shared.recipe_version, day=0, slot="dinner"
    ).eaters.set([lily])
    client.post(f"/settings/people/{lily.pk}/remove/")
    assert not sp.household.members.filter(pk=lily.pk).exists()


# --- Saving is all or nothing -------------------------------------------------------------------


def test_household_and_people_save_atomically(household, ava, monkeypatch):
    a = answers(
        allergens=[{"name": "Peanuts"}, {"name": "Sesame"}],
        people=[{"name": "Jaden"}, {"name": "Ava", "allergens": [{"name": "Fish"}]}],
    )
    _, ids = household_answers(household)

    def boom(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(services, "_save_people", boom)
    with pytest.raises(RuntimeError):
        save_settings(household, a, ["allergens", "people"], ids)
    assert [e.name for e in saved(household).allergens] == ["Peanuts"]
    ava.refresh_from_db()
    assert ava.allergens == [{"name": "Shellfish", "custom": False}]


def test_save_settings_never_touches_another_households_people(household, other):
    theirs = other.household.members.get(name="Ava")
    with pytest.raises(HouseholdMember.DoesNotExist):
        save_settings(household, answers(), ["people"], [household.members.first().pk, theirs.pk])
    theirs.refresh_from_db()
    assert theirs.portion_size == Decimal("0.75")


# --- Email and password -------------------------------------------------------------------------


def confirm_link(message):
    link = re.search(r"https?://testserver(/settings/email/confirm/[^/\s]+/)", message.body)
    return link.group(1)


def change_email(client, email="jaden.new@example.com"):
    return client.post("/settings/email/", {"email": email, "password": PASSWORD})


def test_email_change_waits_for_the_link(client, user):
    response = change_email(client, "Jaden.New@example.com")
    assert response["Location"] == "/settings/email/sent/"
    page = client.get("/settings/email/sent/").content.decode()
    assert "We sent a link to jaden.new@example.com" in page
    user.refresh_from_db()
    assert user.email == "jaden@example.com"

    [message] = mail.outbox
    assert message.to == ["jaden.new@example.com"]
    assert "Confirm new email" in client.get(confirm_link(message)).content.decode()
    user.refresh_from_db()
    assert user.email == "jaden@example.com"  # opening the link alone changes nothing
    client.post(confirm_link(message))
    user.refresh_from_db()
    assert user.email == "jaden.new@example.com"
    assert list(EmailAddress.objects.filter(user=user).values_list("email", "primary")) == [
        ("jaden.new@example.com", True)
    ]
    assert client.get(confirm_link(message)).status_code == 400  # used once


def test_link_works_without_logging_in(client, user):
    change_email(client)
    response = Client().post(confirm_link(mail.outbox[0]))
    assert response["Location"] == "/login/"
    user.refresh_from_db()
    assert user.email == "jaden.new@example.com"


def test_pending_email_cant_log_in_or_reset(client, user):
    change_email(client)
    assert not EmailAddress.objects.filter(email__iexact="jaden.new@example.com").exists()
    reset = ResetPasswordForm(data={"email": "jaden.new@example.com"})
    assert reset.is_valid()  # allauth never says whether an address has an account
    assert reset.users == []
    assert not Client().login(username="jaden.new@example.com", password=PASSWORD)
    response = Client().post("/login/", {"login": "jaden.new@example.com", "password": PASSWORD})
    assert response.status_code == 200  # the form again, not a redirect in
    assert Client().login(username="jaden@example.com", password=PASSWORD)


def test_a_newer_change_replaces_the_older_link(client, user):
    change_email(client, "first@example.com")
    change_email(client, "second@example.com")
    first, second = mail.outbox
    assert client.post(confirm_link(first)).status_code == 400
    client.post(confirm_link(second))
    user.refresh_from_db()
    assert user.email == "second@example.com"


def test_email_change_needs_the_current_password(client, user):
    response = client.post("/settings/email/", {"email": "new@example.com", "password": "nope"})
    assert response.status_code == 400
    assert "That isn&#x27;t your current password." in response.content.decode()
    assert not mail.outbox


def test_email_taken_by_another_account_never_moves(client, user, other):
    change_email(client, "other@example.com")
    client.post(confirm_link(mail.outbox[0]))
    user.refresh_from_db()
    assert user.email == "jaden@example.com"
    assert get_user_model().objects.get(pk=other.pk).email == "other@example.com"


def test_resend_waits_a_few_minutes(client, user):
    change_email(client)
    for _ in range(10):
        response = client.post("/settings/email/sent/", follow=True)
    assert len(mail.outbox) == 1
    assert "Link already sent. Wait a few minutes before sending another." in toasts(response)


def test_email_sent_without_a_pending_change_goes_back(client):
    assert client.get("/settings/email/sent/")["Location"] == "/settings/email/"


def test_email_form_limits_password_guesses(client, user):
    for _ in range(5):
        client.post("/settings/email/", {"email": "new@example.com", "password": "nope"})
    response = change_email(client)
    assert response.status_code == 429
    assert not mail.outbox


def test_password_form_limits_guesses(client, user):
    wrong = {"oldpassword": "wrong", "password1": "new-plum-kettle-50", "password2": "x"}
    for _ in range(5):
        client.post("/settings/password/", wrong)
    response = client.post("/settings/password/", wrong)
    assert response.status_code == 429
    assert "Too many tries. Wait a minute and try again." in toasts(response)


def test_password_change_keeps_you_signed_in(client, user):
    response = client.post(
        "/settings/password/",
        {
            "oldpassword": PASSWORD,
            "password1": "new-plum-kettle-50",
            "password2": "new-plum-kettle-50",
        },
        follow=True,
    )
    assert response.redirect_chain == [("/settings/", 302)]
    assert "Password changed" in toasts(response)
    user.refresh_from_db()
    assert user.check_password("new-plum-kettle-50")
    assert client.get("/settings/").status_code == 200


def test_password_change_rejects_a_wrong_current_password(client, user):
    response = client.post(
        "/settings/password/",
        {
            "oldpassword": "wrong",
            "password1": "new-plum-kettle-50",
            "password2": "new-plum-kettle-50",
        },
    )
    assert response.status_code == 400
    assert "Couldn't save. Check Current password." in toasts(response)
    user.refresh_from_db()
    assert user.check_password(PASSWORD)


# --- Diet changes and plan warnings (#55) -------------------------------------------------------


def test_new_exclusion_gives_a_diet_warning():
    """Docs/onboarding.md: meals that now break an exclusion get a warning badge.

    Runs once #55's `plan_warnings` is on main; the badge itself is checked in #59 and #35.
    """
    warnings = pytest.importorskip("planning.services.warnings")
    sp = sample_plan()
    assert not [w for w in warnings.plan_warnings(sp.plan) if w.kind == warnings.DIET]
    client = Client()
    client.force_login(sp.household.owner)
    response = client.post("/settings/allergens/", {"allergens-everyone": ["Sesame"]})
    assert response.status_code == 302
    sp.plan.refresh_from_db()
    assert [w for w in warnings.plan_warnings(sp.plan) if w.kind == warnings.DIET]
