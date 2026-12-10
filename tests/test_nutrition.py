"""Nutrition (#68): the calculation, the page, and the Macro Bar (docs/nutrition.md)."""

import datetime
from decimal import Decimal

import pytest
from django.template import engines
from django.urls import reverse
from django_cotton.compiler_regex import CottonCompiler

from accounts.models import Household, HouseholdMember
from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account
from catalog.models import StorageRule
from planning.models import Meal, MealPlan, PlanState
from planning.services.nutrition import (
    Macros,
    recipe_nutrition,
    week_nutrition,
    week_nutrition_by_eater,
)
from rotation.services.weeks import household_today, week_start
from tests.test_recipes import ingredient, make_recipe

pytestmark = pytest.mark.django_db
PASSWORD = "plum-kettle-49"
MONDAY = datetime.date(2026, 11, 16)
URL = reverse("planning:nutrition")


def fdc(**values):
    """Nutrient fields for a shared ingredient, as the seed loader writes them."""
    return {
        "kcal": Decimal(values["kcal"]),
        "carbs_g": Decimal(values["carbs"]),
        "protein_g": Decimal(values["protein"]),
        "fat_g": Decimal(values["fat"]),
        "fdc_id": 1,
        "fdc_data_type": "sr_legacy",
        **({"portion_grams": Decimal(values["grams"])} if "grams" in values else {}),
        **({"portion_ml": Decimal(values["ml"])} if "ml" in values else {}),
    }


RICE = {"kcal": "130", "carbs": "28.2", "protein": "2.7", "fat": "0.3"}


@pytest.fixture
def rule():
    return StorageRule.objects.create(
        slug="cooked-grains", food_type="Cooked grains", fridge_days=4, freezer_days=60
    )


@pytest.fixture
def home(client):
    user = create_account(OnboardingAnswers(), "me@example.com", PASSWORD, name="Jaden")
    client.force_login(user)
    household = Household.objects.get(owner=user)
    household.members.all().delete()
    HouseholdMember.objects.create(household=household, name="Jaden", is_owner=True)
    HouseholdMember.objects.create(household=household, name="Anwaar", portion_size="0.5")
    return household


def member(household, name):
    return household.members.get(name=name)


@pytest.fixture
def rice(rule):
    """Cooked white rice, 150 g a serving."""
    cooked = ingredient("cooked-white-rice", **fdc(**RICE))
    return make_recipe("rice", rule, title="Rice", lines=[(cooked, "600")], yield_amount="4")[1]


def plan(household, start=MONDAY, state=PlanState.UPCOMING):
    return MealPlan.objects.create(
        household=household, start_date=start, days=7, cook_dates=[start], state=state
    )


def meal(meal_plan, version, day=0, slot="dinner", eaters=None, override=None):
    row = Meal.objects.create(
        plan=meal_plan,
        recipe_version=version,
        date=meal_plan.start_date + datetime.timedelta(days=day),
        slot=slot,
        servings_override=override,
    )
    row.eaters.set(eaters if eaters is not None else meal_plan.household.members.all())
    return row


# Calculation: the acceptance examples


def test_single_ingredient_per_serving(rice):
    values = recipe_nutrition(rice)
    assert values.kcal == Decimal("195")
    assert values.kcal_shown == 200
    assert values.grams_shown == {"carbs": 42, "protein": 4, "fat": 0}


def test_eater_scaling(home, rice):
    meal(plan(home), rice)
    jaden, anwaar = member(home, "Jaden"), member(home, "Anwaar")
    assert week_nutrition(home, MONDAY, jaden).total.kcal == Decimal("195")
    assert week_nutrition(home, MONDAY, anwaar).total.kcal == Decimal("97.5")
    assert week_nutrition(home, MONDAY, jaden).total.kcal_shown == 200
    assert week_nutrition(home, MONDAY, anwaar).total.kcal_shown == 100
    # Full precision until display: 292.5 kcal, shown as 290 (the doc's 300 adds rounded rows).
    assert week_nutrition(home, MONDAY).total.kcal == Decimal("292.5")


def test_a_servings_override_scales_each_eaters_share(home, rice):
    meal(plan(home), rice, override=Decimal("3"))
    # Default servings 1.5; the override doubles everyone's share.
    assert week_nutrition(home, MONDAY, member(home, "Jaden")).total.kcal == Decimal("390")
    assert week_nutrition(home, MONDAY, member(home, "Anwaar")).total.kcal == Decimal("195")
    assert week_nutrition(home, MONDAY).total.kcal == Decimal("585")


def test_a_component_counts_once_per_serving(rule):
    raw = ingredient("raw-rice", **fdc(kcal="365", carbs="80", protein="7.1", fat="0.7"))
    _, component = make_recipe(
        "steamed-rice",
        rule,
        kind="component",
        lines=[(raw, "330")],
        yield_amount="1000",
        yield_unit="g",
        serving="150",
    )
    _, bowl = make_recipe("bowl", rule, components=[(component, "150")], yield_amount="1")
    # 150 g of a 1,000 g batch made from 330 g raw rice: 49.5 g raw rice a serving.
    expected = Decimal("49.5") * Decimal("3.65")
    assert recipe_nutrition(bowl).kcal == expected
    assert recipe_nutrition(component).kcal == expected


def test_volume_and_count_values_use_their_own_basis(rule):
    oil = ingredient(
        "olive-oil",
        "volume",
        **fdc(kcal="800", carbs="0", protein="0", fat="91", grams="13.5", ml="15"),
    )
    egg = ingredient(
        "egg", "count", **fdc(kcal="72", carbs="0.4", protein="6.3", fat="4.8", grams="50")
    )
    _, version = make_recipe("eggs", rule, lines=[(oil, "15"), (egg, "4")], yield_amount="2")
    assert recipe_nutrition(version).kcal == (Decimal("120") + Decimal("288")) / 2


def test_missing_data_leaves_the_meal_out(home, rule, rice):
    edamame = ingredient("edamame", owner=home, name="Edamame")
    _, snack = make_recipe(
        "edamame-snack", rule, owner=home, title="Salted edamame", lines=[(edamame, "50")]
    )
    assert recipe_nutrition(snack) is None
    week_plan = plan(home)
    for day in range(7):
        meal(week_plan, rice, day=day, slot="lunch")
    meal(week_plan, rice, day=0, slot="dinner")
    meal(week_plan, rice, day=1, slot="dinner")
    meal(week_plan, snack, day=2, slot="snack")
    week = week_nutrition(home, MONDAY)
    assert (week.counted_meals, week.total_meals) == (9, 10)
    assert week.missing_titles == ["Salted edamame"]
    assert week.total.kcal == Decimal("292.5") * 9
    assert [row.version.title for row in week.top_recipes] == ["Rice"]


def test_a_nested_component_without_data_has_no_data(rule):
    plain = ingredient("plain", owner=None)
    _, sauce = make_recipe(
        "sauce",
        rule,
        kind="component",
        lines=[(plain, "100")],
        yield_amount="100",
        yield_unit="g",
        serving="25",
    )
    _, dish = make_recipe("dish", rule, components=[(sauce, "50")], yield_amount="2")
    assert recipe_nutrition(dish) is None


def test_day_totals_and_the_daily_average_skip_empty_days(home, rice):
    week_plan = plan(home)
    meal(week_plan, rice, day=0)
    meal(week_plan, rice, day=0, slot="lunch")
    meal(week_plan, rice, day=3)
    week = week_nutrition(home, MONDAY, member(home, "Jaden"))
    assert [day.macros.kcal for day in week.days] == [390, 0, 0, 195, 0, 0, 0]
    assert week.days_counted == 2
    assert week.daily_average.kcal == Decimal("292.5")


def test_macro_percent_uses_4_4_9():
    values = Macros(kcal=Decimal(0), carbs=Decimal(50), protein=Decimal(25), fat=Decimal(10))
    # 200 + 100 + 90 = 390 macro kcal.
    assert values.percents_shown == {"carbs": 51, "protein": 26, "fat": 23}


def test_the_week_covers_every_dated_meal_across_plans(home, rice):
    first, second = (
        plan(home, MONDAY - datetime.timedelta(days=3)),
        plan(home, MONDAY + datetime.timedelta(days=4)),
    )
    meal(first, rice, day=3)  # Monday
    meal(first, rice, day=2)  # Sunday before: another week
    meal(second, rice, day=2)  # Sunday
    meal(second, rice, day=3)  # next Monday
    removed = plan(home, state=PlanState.REMOVED)
    meal(removed, rice)
    week = week_nutrition(home, MONDAY)
    assert sorted(m.meal.date.weekday() for m in week.meals) == [0, 6]


def test_another_households_meals_and_eaters_stay_out(home, rice):
    other_user = create_account(OnboardingAnswers(), "them@example.com", PASSWORD, name="Them")
    other = Household.objects.get(owner=other_user)
    meal(plan(other), rice)
    assert week_nutrition(home, MONDAY).total_meals == 0
    with pytest.raises(ValueError):
        week_nutrition(home, MONDAY, other.members.first())


def test_the_week_reads_in_a_bounded_number_of_queries(
    home, rule, rice, django_assert_max_num_queries
):
    raw = ingredient("raw", **fdc(**RICE))
    _, component = make_recipe(
        "base",
        rule,
        kind="component",
        lines=[(raw, "500")],
        yield_amount="1000",
        yield_unit="g",
        serving="100",
    )
    versions = [
        make_recipe(f"dish-{n}", rule, lines=[(raw, "100")], components=[(component, "100")])[1]
        for n in range(6)
    ]
    week_plan = plan(home)
    for n, version in enumerate(versions):
        meal(week_plan, version, day=n)
        meal(week_plan, rice, day=n, slot="lunch")
    members = list(home.members.all())
    with django_assert_max_num_queries(8):
        by_eater, everyone = week_nutrition_by_eater(home, MONDAY, members)
    assert everyone.total_meals == 12
    assert all(week.counted_meals == 12 for week in by_eater)


# Page


def test_visitors_go_to_login(client):
    assert client.get(URL).status_code == 302


def test_the_owner_tab_is_first_and_selected(client, home, rice):
    meal(plan(home), rice)
    response = client.get(URL, {"week": MONDAY.isoformat()})
    tabs = response.context["tabs"]
    assert [tab["label"] for tab in tabs] == ["You", "Anwaar", "Everyone"]
    assert tabs[0]["selected"]
    body = response.content.decode()
    assert "Nov 16–22" in body
    assert "200" in body and "kcal a day" in body
    assert "Calories by day" in body
    assert "Estimates from USDA FoodData Central ingredient data. Not medical advice." in body
    assert "Counts" not in body


def test_everyone_shows_a_row_per_eater_and_no_chart(client, home, rice):
    meal(plan(home), rice)
    response = client.get(URL, {"week": MONDAY.isoformat(), "eater": "everyone"})
    rows = response.context["eater_rows"]
    assert [(row["label"], row["kcal"]) for row in rows] == [
        ("You", 200),
        ("Anwaar", 100),
    ]
    assert "Calories by day" not in response.content.decode()
    assert [row["kcal"] for row in response.context["top"]] == [290]


def test_the_partial_note_names_recipes_without_data(client, home, rule, rice):
    edamame = ingredient("edamame", owner=home, name="Edamame")
    _, snack = make_recipe(
        "edamame-snack", rule, owner=home, title="Salted edamame", lines=[(edamame, "50")]
    )
    week_plan = plan(home)
    meal(week_plan, rice)
    meal(week_plan, snack, slot="snack")
    body = client.get(URL, {"week": MONDAY.isoformat()}).content.decode()
    assert "Counts 1 of 2 meals. Salted edamame has no nutrition data yet." in body


def test_empty_states(client, home, rule, rice):
    response = client.get(URL, {"week": MONDAY.isoformat()})
    assert response.context["state"] == "nothing_planned"
    assert "Nothing planned this week" in response.content.decode()
    assert 'aria-label="Whose nutrition"' not in response.content.decode()

    edamame = ingredient("edamame", owner=home, name="Edamame")
    _, snack = make_recipe("edamame-snack", rule, owner=home, lines=[(edamame, "50")])
    meal(plan(home), snack, eaters=[member(home, "Jaden")])
    response = client.get(URL, {"week": MONDAY.isoformat()})
    assert response.context["state"] == "no_data"
    assert "No nutrition data for this week yet" in response.content.decode()

    assert 'aria-label="Whose nutrition"' not in response.content.decode()

    meal(plan(home), rice, eaters=[member(home, "Jaden")])
    anwaar = member(home, "Anwaar")
    response = client.get(URL, {"week": MONDAY.isoformat(), "eater": anwaar.pk})
    assert response.context["state"] == "not_on_meals"
    body = response.content.decode()
    assert "Anwaar isn't on any meals this week" in body
    assert "Open planner" in body


def test_the_week_picker_steps_a_week_at_a_time(client, home):
    response = client.get(URL, {"week": "2026-11-18", "eater": "everyone"})
    assert response.context["range_label"] == "Nov 16–22"
    assert "week=2026-11-09" in response.context["previous_url"]
    assert "week=2026-11-23" in response.context["next_url"]
    assert "eater=everyone" in response.context["next_url"]
    assert client.get(URL, {"week": "junk"}).status_code == 200


@pytest.mark.parametrize("week", ["0001-01-01", "9999-12-31"])
def test_a_week_at_the_ends_of_the_calendar_falls_back_to_this_week(client, home, week):
    response = client.get(URL, {"week": week})
    assert response.status_code == 200
    this_week = week_start(household_today(home))
    previous = (this_week - datetime.timedelta(days=7)).isoformat()
    assert f"week={previous}&" in response.context["previous_url"]


def test_another_households_eater_is_404(client, home):
    other_user = create_account(OnboardingAnswers(), "them@example.com", PASSWORD, name="Them")
    other = Household.objects.get(owner=other_user)
    assert client.get(URL, {"eater": other.members.first().pk}).status_code == 404
    assert client.get(URL, {"eater": "nope"}).status_code == 404


def test_us_units_change_no_numbers(client, home, rice):
    meal(plan(home), rice)

    def page():
        body = client.get(URL, {"week": MONDAY.isoformat()}).content.decode()
        return body[body.index("<main") : body.index("</main>")]

    metric = page()
    home.units = "us"
    home.save(update_fields=["units"])
    assert page() == metric


def test_eater_names_are_escaped(client, home, rice):
    HouseholdMember.objects.filter(household=home, name="Anwaar").update(name="<b>Ann</b>")
    meal(plan(home), rice)
    body = client.get(URL, {"week": MONDAY.isoformat(), "eater": "everyone"}).content.decode()
    assert "<b>Ann</b>" not in body
    assert "&lt;b&gt;Ann&lt;/b&gt;" in body


def test_the_page_reads_in_a_bounded_number_of_queries(
    client, home, rice, django_assert_max_num_queries
):
    week_plan = plan(home)
    for day in range(7):
        meal(week_plan, rice, day=day)
    with django_assert_max_num_queries(16):
        client.get(URL, {"week": MONDAY.isoformat(), "eater": "everyone"})


# Macro Bar and Macro Mini


def test_the_recipe_page_shows_the_macro_bar(client, home, rice):
    body = client.get(reverse("catalog:recipe", args=[rice.recipe_id])).content.decode()
    assert "200 kcal" in body and "per serving" in body
    assert "Carbs 42 g" in body


def test_a_recipe_without_data_says_so_and_shows_no_zeros(client, home, rule):
    edamame = ingredient("edamame", owner=home, name="Edamame")
    recipe, _ = make_recipe("edamame-snack", rule, owner=home, lines=[(edamame, "50")])
    body = client.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    assert "No data yet" in body
    assert "0 kcal" not in body


def test_macro_mini_renders_nothing_without_data(rice):
    markup = CottonCompiler().process('<c-nutrition.macro-mini :macros="macros" />')
    template = engines["django"].from_string(markup)
    shown = template.render({"macros": recipe_nutrition(rice)})
    assert "200 kcal" in shown and "42" in shown
    assert template.render({"macros": None}).strip() == ""


# Planner


def test_planner_today_shows_todays_nutrition_per_eater(client, home, rice):
    today = household_today(home)
    meal(plan(home, start=week_start(today)), rice, day=today.weekday())
    response = client.get(reverse("planning:planner"))
    rows = response.context["today_nutrition"]
    assert [(row["label"], row["kcal"]) for row in rows] == [("You", 200), ("Anwaar", 100)]
    body = response.content.decode()
    assert "Today&#x27;s nutrition" in body
    assert reverse("planning:nutrition") in body


def test_planner_hides_todays_nutrition_without_data(client, home, rule):
    edamame = ingredient("edamame", owner=home, name="Edamame")
    _, snack = make_recipe("edamame-snack", rule, owner=home, lines=[(edamame, "50")])
    today = household_today(home)
    meal(plan(home, start=week_start(today)), snack, day=today.weekday())
    response = client.get(reverse("planning:planner"))
    assert response.context["today_nutrition"] == []
    assert "Today&#x27;s nutrition" not in response.content.decode()
