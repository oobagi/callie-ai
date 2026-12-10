"""The onboarding wizard: steps, validation, resume, and account creation (#33)."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client

from accounts.forms import format_amount, parse_amount
from accounts.models import Household
from accounts.onboarding import SESSION_KEY, OnboardingAnswers, Step
from accounts.services import create_account
from catalog.models import Equipment, OwnedEquipment
from planning.models import MealPlan, PlanTemplate

PASSWORD = "plum-kettle-49"
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clear_rate_limits():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def equipment():
    # The real list arrives with the seed (#23, #24); tests make their own rows.
    return [
        Equipment.objects.create(slug="oven", name="Oven"),
        Equipment.objects.create(slug="stovetop", name="Stovetop"),
        Equipment.objects.create(slug="air-fryer", name="Air fryer"),
    ]


def url(step):
    return f"/onboarding/{step}/"


def saved(client) -> OnboardingAnswers:
    return OnboardingAnswers.model_validate(client.session[SESSION_KEY])


def post(client, step, data, **extra):
    return client.post(url(step), data, **extra)


def seed(client, **answers):
    session = client.session
    OnboardingAnswers(**answers).to_session(session)
    session.save()


def done_through(step):
    """Completed-step values for every step before `step`."""
    steps = list(Step)
    return [s.value for s in steps[: steps.index(step)]]


MIXED_STEPS = [
    ("household", {"household_name": "Rivera home", "timezone": "America/Chicago", "units": "us"}),
    (
        "people",
        {
            "people_count": "3",
            "key-0": "0",
            "name-0": "You",
            "portion-0": "1",
            "key-1": "",
            "name-1": "Ava",
            "portion-1": "¾",
            "key-2": "",
            "name-2": "Leo",
            "portion-2": "1½",
        },
    ),
    ("goals", {"goals": ["save_time", "reduce_waste"]}),
    ("meals", {"meals": ["breakfast", "dinner"], "snacks": "1"}),
    ("diet", {"diet": ["Halal", "Low-carb"], "strict-Halal": "must", "strict-Low-carb": "prefer"}),
    (
        "allergens",
        {
            "allergens-everyone": ["Peanuts"],
            "allergen_new-everyone": "nightshades",
            "allergens-p1": ["Shellfish"],
            "none-p2": "1",
        },
    ),
    ("dislikes", {"dislikes": ["Olives"], "dislike_new": "cilantro"}),
    ("cuisines", {"cuisines": ["Korean", "korean"], "cuisine_new": "Ethiopian"}),
    ("cooking", {"equipment": ["oven", "stovetop"], "cook_days": ["2", "6"], "effort": "medium"}),
    ("repetition", {"repeat_tolerance": "medium", "leftovers": "1"}),
]


def walk(client, steps=MIXED_STEPS):
    for step, data in steps:
        response = post(client, step, data)
        assert response.status_code == 302, (step, response.content.decode()[:2000])
    return response


# --- Helpers ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [("¾", "0.75"), ("1½", "1.50"), ("1 1/2", "1.50"), ("3/4", "0.75"), ("2", "2.00")],
)
def test_portion_text_parses(text, value):
    assert parse_amount(text) == Decimal(value)


@pytest.mark.parametrize("text", ["", "lots", "1/0"])
def test_bad_portion_text_is_none(text):
    assert parse_amount(text) is None


def test_portions_show_as_fractions():
    assert [format_amount(v) for v in ["0.25", "0.75", "1", "1.75", "2.10"]] == [
        "¼",
        "¾",
        "1",
        "1¾",
        "2.1",
    ]


# --- Intro, progress, resume -----------------------------------------------------------------


def test_join_starts_onboarding(client):
    response = client.get("/join/")
    assert response.status_code == 302
    assert response.url == "/onboarding/"


def test_intro_shows_and_links_to_the_first_step(client):
    response = client.get("/onboarding/")
    assert response.status_code == 200
    assert b"Ten quick steps" in response.content
    assert b'href="/onboarding/household/"' in response.content


def test_household_step_shows_defaults_and_progress(client):
    response = client.get(url("household"))
    html = response.content.decode()
    assert response.status_code == 200
    assert 'value="metric" checked' in html
    assert 'aria-valuenow="8"' in html  # 1 of 12
    assert "First, tell me about your household.</h1>" in html
    assert "Skip for now" not in html


def test_later_steps_wait_for_earlier_ones(client):
    response = client.get(url("diet"))
    assert response.status_code == 302
    assert response.url == url("household")


def test_unknown_step_is_404(client):
    assert client.get(url("pets")).status_code == 404


def test_leaving_and_returning_resumes_at_the_first_unfinished_step(client, equipment):
    walk(client, MIXED_STEPS[:4])
    # A new visit to the start, or to /join/, lands on Diet.
    response = client.get("/onboarding/")
    assert response.url == url("diet")
    assert client.get("/join/").url == url("diet")
    # Nothing typed earlier was lost.
    answers = saved(client)
    assert answers.household_name == "Rivera home"
    assert [p.name for p in answers.people] == ["You", "Ava", "Leo"]


def test_back_keeps_answers_and_continue_moves_on(client, equipment):
    walk(client, MIXED_STEPS[:2])
    response = client.get(url("household"))
    assert 'value="Rivera home"' in response.content.decode()
    assert 'href="/onboarding/?start"' in response.content.decode()
    response = post(client, "household", MIXED_STEPS[0][1])
    assert response.url == url("people")
    assert client.get(url("people")).status_code == 200


def test_signed_in_owners_skip_onboarding(client):
    user = create_account(OnboardingAnswers(), "cook@example.com", PASSWORD)
    client.force_login(user)
    assert client.get("/onboarding/").url == "/planner/"
    assert client.get(url("people")).url == "/planner/"


# --- Validation keeps other answers ----------------------------------------------------------


def test_invalid_timezone_is_a_field_error_and_keeps_the_rest(client):
    seed(client, household_name="Old name", completed_steps=["household"])
    response = post(client, "household", {"household_name": "New name", "timezone": "Mars/Base"})
    html = response.content.decode()
    assert response.status_code == 400
    assert "Choose a valid time zone." in html
    assert 'value="New name"' in html  # what was typed stays on the page
    assert saved(client).household_name == "Old name"  # nothing saved from the bad submit


def test_people_need_names_and_positive_portions(client):
    seed(client, completed_steps=done_through(Step.PEOPLE))
    response = post(
        client,
        "people",
        {"people_count": "2", "name-0": "You", "portion-0": "0", "name-1": "", "portion-1": "1"},
    )
    html = response.content.decode()
    assert response.status_code == 400
    assert "Use a portion from ¼ to 5." in html
    assert "Enter a name." in html
    assert [p.name for p in saved(client).people] == ["You"]


def test_add_and_remove_a_person_without_saving(client):
    seed(client, completed_steps=done_through(Step.PEOPLE))
    response = post(
        client,
        "people",
        {"people_count": "1", "key-0": "0", "name-0": "You", "portion-0": "1", "action": "add"},
    )
    assert response.status_code == 200
    assert response.content.decode().count("eater-row__name") == 2
    assert "Enter a name." not in response.content.decode()
    response = post(
        client,
        "people",
        {
            "people_count": "2",
            "name-0": "You",
            "portion-0": "1",
            "name-1": "Ava",
            "portion-1": "1",
            "action": "remove-1",
        },
    )
    assert response.content.decode().count("eater-row__name") == 1
    assert Step.PEOPLE not in saved(client).completed_steps


def test_the_owner_row_cannot_be_removed(client):
    seed(client, completed_steps=done_through(Step.PEOPLE))
    response = post(
        client,
        "people",
        {"people_count": "1", "name-0": "You", "portion-0": "1", "action": "remove-0"},
    )
    assert response.content.decode().count("eater-row__name") == 1


def test_no_more_than_eight_people(client):
    seed(client, completed_steps=done_through(Step.PEOPLE))
    data = {"people_count": "9", "action": "add"}
    for i in range(9):
        data |= {f"name-{i}": f"P{i}", f"portion-{i}": "1"}
    html = post(client, "people", data).content.decode()
    assert html.count("eater-row__name") == 8
    assert "Add a person" not in html


def test_meals_need_one_and_snacks_stay_in_bounds(client):
    seed(client, completed_steps=done_through(Step.MEALS))
    response = post(client, "meals", {"snacks": "4"})
    html = response.content.decode()
    assert "Pick at least one meal." in html
    assert "Enter a whole number from 0 to 3." in html
    assert saved(client).meals == ["breakfast", "lunch", "dinner"]


def test_vegetarian_or_vegan_with_pescatarian_is_allowed(client):
    seed(client, completed_steps=done_through(Step.DIET))
    for meatless in ("Vegetarian", "Vegan"):
        response = post(
            client,
            "diet",
            {
                "diet": [meatless, "Pescatarian"],
                f"strict-{meatless}": "must",
                "strict-Pescatarian": "must",
            },
        )
        assert response.status_code == 302
        assert [(e.name, e.firm) for e in saved(client).diet] == [
            (meatless, True),
            ("Pescatarian", True),
        ]


def test_diet_describes_an_error_only_when_there_is_one(client):
    seed(client, completed_steps=done_through(Step.DIET))
    assert "diet_error" not in client.get(url("diet")).content.decode()
    long_name = "x" * 81
    response = post(client, "diet", {"diet": [], "diet_new": long_name, "action": "continue"})
    html = response.content.decode()
    assert response.status_code == 400
    assert 'aria-describedby="diet_error"' in html
    assert 'id="diet_error"' in html


def test_cooking_needs_a_cook_day_and_effort(client, equipment):
    seed(client, completed_steps=done_through(Step.COOKING))
    html = post(client, "cooking", {"equipment": ["oven"]}).content.decode()
    assert "Pick at least one cook day." in html
    assert "Pick an effort level." in html
    assert 'value="oven" checked' in html


def test_unknown_equipment_is_ignored(client, equipment):
    seed(client, completed_steps=done_through(Step.COOKING))
    post(client, "cooking", {"equipment": ["oven", "laser"], "cook_days": ["0"], "effort": "low"})
    assert saved(client).equipment == ["oven"]


def test_long_custom_entries_are_rejected(client):
    seed(client, completed_steps=done_through(Step.DISLIKES))
    response = post(client, "dislikes", {"dislike_new": "x" * 81})
    assert response.status_code == 400
    assert "Keep it under 80 characters." in response.content.decode()


# --- Optional steps and "none" versus unanswered ---------------------------------------------


@pytest.mark.parametrize("step", ["goals", "dislikes", "cuisines"])
def test_optional_steps_can_be_skipped(client, step):
    seed(client, completed_steps=done_through(Step(step)))
    assert "Skip for now" in client.get(url(step)).content.decode()
    response = post(client, step, {"action": "skip", "goals": ["budget"], "dislikes": ["Olives"]})
    assert response.status_code == 302
    answers = saved(client)
    assert getattr(answers, step) is None
    assert step in answers.completed_steps


def test_continue_with_nothing_picked_is_an_explicit_none(client):
    seed(client, completed_steps=done_through(Step.GOALS))
    post(client, "goals", {})
    assert saved(client).goals == []


def test_allergens_need_an_answer_for_everyone(client):
    seed(client, completed_steps=done_through(Step.ALLERGENS))
    response = post(client, "allergens", {})
    assert response.status_code == 400
    assert "Pick what everyone avoids, or No allergies." in response.content.decode()


def test_no_allergies_differs_from_unanswered(client):
    seed(
        client,
        people=[{"name": "You"}, {"name": "Ava"}],
        completed_steps=done_through(Step.ALLERGENS),
    )
    post(client, "allergens", {"none-everyone": "1", "none-p1": "1"})
    answers = saved(client)
    assert answers.allergens == []  # explicit "none known"
    assert answers.people[0].allergens is None  # never answered for You
    assert answers.people[1].allergens == []


def test_no_allergies_and_an_allergen_conflict(client):
    seed(client, completed_steps=done_through(Step.ALLERGENS))
    response = post(client, "allergens", {"none-everyone": "1", "allergens-everyone": ["Milk"]})
    assert "Pick No allergies or choose allergens, not both." in response.content.decode()


def test_custom_entries_merge_with_presets_without_duplicates(client):
    seed(client, completed_steps=done_through(Step.CUISINES))
    post(client, "cuisines", {"cuisines": ["Korean"], "cuisine_new": "  korean "})
    assert saved(client).cuisines == ["Korean"]


def test_adding_a_custom_allergen_shows_it_picked_without_saving(client):
    seed(client, completed_steps=done_through(Step.ALLERGENS))
    response = post(
        client,
        "allergens",
        {"allergen_new-everyone": "Nightshades", "action": "add-allergens-everyone"},
    )
    html = response.content.decode()
    assert response.status_code == 200
    assert 'value="Nightshades" checked' in html
    assert saved(client).allergens is None


# --- Review ----------------------------------------------------------------------------------


def test_review_shows_combined_restrictions_and_flags_custom_allergens(client, equipment):
    walk(client)
    response = client.get(url("review"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "One thing needs a look: allergens." in html
    assert "Confirm what “nightshades” covers" in html
    # Ava: everyone's rules plus her own shellfish; firm diets count, preferences don't.
    assert "Halal · Peanuts · nightshades · Shellfish" in html
    assert "Low-carb ·" not in html.split("What each person never eats")[1]
    assert 'href="/onboarding/diet/?return=review"' in html
    assert "img/equipment/oven.png" in html and ">Oven</span>" in html
    assert "img/equipment/stovetop.png" in html and ">Stovetop</span>" in html
    assert "Wed, Sun · Medium effort" in html


def test_review_warns_when_no_equipment_is_picked(client, equipment):
    steps = [
        (step, {**data, "equipment": []} if step == "cooking" else data)
        for step, data in MIXED_STEPS
    ]
    walk(client, steps)
    assert saved(client).equipment == []
    html = client.get(url("review")).content.decode()
    assert "No equipment picked." in html
    assert "Some things need a look: allergens, cooking." in html


def test_review_has_no_equipment_warning_when_some_is_picked(client, equipment):
    walk(client)
    assert "No equipment picked." not in client.get(url("review")).content.decode()


def test_never_eats_list_ignores_case_when_merging(client, equipment):
    steps = [
        (
            step,
            {
                **data,
                "allergens-p1": ["Peanuts"],
                "allergen_new-p1": "Nightshades",
                "allergen_new-everyone": "nightshades",
            }
            if step == "allergens"
            else data,
        )
        for step, data in MIXED_STEPS
    ]
    walk(client, steps)
    html = client.get(url("review")).content.decode().split("What each person never eats")[1]
    ava = html.split("Ava")[1].split("</li>")[0]
    assert ava.count("ightshades") == 1
    assert "nightshades" in ava
    assert ava.count("Peanuts") == 1


def test_editing_from_review_returns_to_review(client, equipment):
    walk(client)
    page = client.get(url("diet") + "?return=review").content.decode()
    assert 'name="return" value="review"' in page
    response = post(client, "diet", {"diet": [], "return": "review"})
    assert response.url == url("review")


def test_join_waits_for_review(client, equipment):
    walk(client)
    assert client.get("/join/").url == url("review")
    assert post(client, "review", {}).url == "/join/"
    response = client.get("/join/")
    assert response.status_code == 200
    assert "Last step: save your plan.</h1>" in response.content.decode()
    assert "I already have an account" in response.content.decode()


def test_join_post_before_review_creates_nothing(client, equipment):
    signup = {"name": "Ana", "email": "cook@example.com", "password": PASSWORD}
    # Nothing answered: back to the intro.
    response = client.post("/join/", signup)
    assert response.status_code == 302
    assert response.url == "/onboarding/"
    # Everything but Review answered: back to Review.
    walk(client)
    response = client.post("/join/", signup)
    assert response.status_code == 302
    assert response.url == url("review")
    assert not get_user_model().objects.exists()
    assert not Household.objects.exists()
    assert "_auth_user_id" not in client.session
    # After Review it works.
    post(client, "review", {})
    assert client.post("/join/", signup).url == "/onboarding/done/"
    assert Household.objects.count() == 1


def test_a_failed_step_has_something_for_the_script_to_focus(client):
    seed(client, completed_steps=done_through(Step.MEALS))
    html = post(client, "meals", {"snacks": "4"}).content.decode()
    assert 'class="onboarding-error"' in html or 'aria-invalid="true"' in html
    assert "js/onboarding.js" in html


# --- Finishing -------------------------------------------------------------------------------


def finish(client, name="Ana", email="cook@example.com"):
    post(client, "review", {})
    return client.post("/join/", {"name": name, "email": email, "password": PASSWORD})


def test_mixed_household_is_saved_on_the_account(client, equipment):
    walk(client)
    response = finish(client)
    assert response.url == "/onboarding/done/"

    household = Household.objects.get(owner__email="cook@example.com")
    assert household.name == "Rivera home"
    assert household.timezone == "America/Chicago"
    assert household.units == "us"
    assert household.goals == ["save_time", "reduce_waste"]
    assert household.meals == ["breakfast", "dinner"]
    assert household.snacks == 1
    assert household.diet == [
        {"name": "Halal", "firm": True, "custom": False},
        {"name": "Low-carb", "firm": False, "custom": False},
    ]
    assert household.allergens == [
        {"name": "Peanuts", "custom": False},
        {"name": "nightshades", "custom": True},
    ]
    assert household.dislikes == ["Olives", "cilantro"]
    assert household.cuisines == ["Korean", "Ethiopian"]
    assert household.cook_days == [2, 6]
    assert household.effort == "medium"
    assert household.repeat_tolerance == "medium"
    assert household.leftovers is True
    assert household.onboarding_step == "done"
    members = list(household.members.all())
    assert [(m.name, m.portion_size, m.is_owner) for m in members] == [
        ("You", Decimal("1.00"), True),
        ("Ava", Decimal("0.75"), False),
        ("Leo", Decimal("1.50"), False),
    ]
    assert members[0].allergens is None
    assert members[1].allergens == [{"name": "Shellfish", "custom": False}]
    assert members[2].allergens == []
    owned = OwnedEquipment.objects.filter(household=household)
    assert sorted(o.equipment.slug for o in owned) == ["oven", "stovetop"]
    assert SESSION_KEY not in client.session


def test_one_person_household_with_defaults(client, equipment):
    steps = [
        ("household", {"household_name": "", "timezone": "UTC", "units": "metric"}),
        ("people", {"people_count": "1", "key-0": "0", "name-0": "You", "portion-0": "1"}),
        ("goals", {"action": "skip"}),
        ("meals", {"meals": ["breakfast", "lunch", "dinner"], "snacks": "0"}),
        ("diet", {}),
        ("allergens", {"none-everyone": "1"}),
        ("dislikes", {"action": "skip"}),
        ("cuisines", {"action": "skip"}),
        ("cooking", {"cook_days": ["6"], "effort": "low"}),
        ("repetition", {"repeat_tolerance": "high"}),
    ]
    walk(client, steps)
    finish(client)
    household = Household.objects.get(owner__email="cook@example.com")
    assert household.members.count() == 1
    assert household.goals is None and household.dislikes is None and household.cuisines is None
    assert household.diet == [] and household.allergens == []
    assert household.leftovers is False
    assert not OwnedEquipment.objects.filter(household=household).exists()


def test_finishing_opens_the_planner_without_generating(client, equipment):
    walk(client)
    finish(client, name="Ana")
    page = client.get("/onboarding/done/")
    html = page.content.decode()
    assert "You're all set, Ana!" in html
    assert 'href="/planner/"' in html
    assert client.get("/planner/").status_code == 200
    # Nothing was made: no saved or dated plans exist yet.
    assert not PlanTemplate.objects.exists()
    assert not MealPlan.objects.exists()


def test_done_needs_an_account(client):
    response = client.get("/onboarding/done/")
    assert response.status_code == 302
    assert response.url.startswith("/login/")


def test_names_are_escaped(client, equipment):
    seed(
        client,
        people=[{"name": "You"}, {"name": "<b>Ava</b>"}],
        completed_steps=done_through(Step.ALLERGENS),
    )
    html = client.get(url("allergens")).content.decode()
    assert "<b>Ava</b>" not in html
    assert "&lt;b&gt;Ava&lt;/b&gt;" in html


# --- Households stay apart -------------------------------------------------------------------


def test_another_household_never_shows_up(client, equipment):
    other = create_account(
        OnboardingAnswers(
            household_name="Neighbors",
            people=[{"name": "Zed"}],
            allergens=[{"name": "Sesame"}],
            equipment=["air-fryer"],
        ),
        "other@example.com",
        PASSWORD,
    )
    walk(client)
    for step in [s for s, _ in MIXED_STEPS] + ["review"]:
        html = client.get(url(step)).content.decode()
        assert "Neighbors" not in html and "Zed" not in html, step
    finish(client)
    mine = Household.objects.get(owner__email="cook@example.com")
    assert mine.pk != other.household.pk
    assert set(mine.members.values_list("name", flat=True)) == {"You", "Ava", "Leo"}
    assert not OwnedEquipment.objects.filter(household=mine, equipment__slug="air-fryer").exists()
    # The neighbor's household is untouched.
    other.household.refresh_from_db()
    assert other.household.name == "Neighbors"
    assert list(other.household.members.values_list("name", flat=True)) == ["Zed"]


def test_a_second_browser_starts_fresh(client, equipment):
    walk(client, MIXED_STEPS[:3])
    stranger = Client()
    assert stranger.get("/onboarding/").status_code == 200
    assert stranger.get(url("people")).url == url("household")


def test_unreadable_session_answers_start_over(client):
    session = client.session
    session[SESSION_KEY] = {"people": "not a list"}
    session.save()
    assert client.get("/onboarding/").status_code == 200
    assert get_user_model().objects.count() == 0
