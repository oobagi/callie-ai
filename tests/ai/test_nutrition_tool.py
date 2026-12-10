"""`read_nutrition` (#31b): the Nutrition page's numbers for Callie and connected agents, on the
sample plan."""

from decimal import Decimal

import pytest
from django.core.cache import cache
from django.urls import reverse

from accounts.models import HouseholdMember
from ai import nutrition_tools
from ai.tools import CallieDeps, callie_tools
from catalog.models import Ingredient
from tests.helpers import sample_plan

from .conftest import make_household
from .test_mcp import RESOURCE, give_token, tool_list
from .test_mcp import call as mcp_call
from .test_plan_tools import call, refused

pytestmark = pytest.mark.django_db

WEEK = "2026-12-14"  # The sample plan's Monday to Sunday week.
JO = 7001
URL = reverse("planning:nutrition")
GRAMS = ("carbs_g", "protein_g", "fat_g")
NO_DATA = dict.fromkeys(("kcal", *GRAMS))


def give_data(ingredients):
    """FDC-shaped values on shared ingredients, with portion weights so every unit counts."""
    ingredients.update(
        kcal=Decimal("120"),
        carbs_g=Decimal("12.5"),
        protein_g=Decimal("6.2"),
        fat_g=Decimal("4.1"),
        portion_grams=Decimal("50"),
        portion_ml=Decimal("15"),
        fdc_id=1,
        fdc_data_type="sr_legacy",
    )


@pytest.fixture
def sp():
    sp = sample_plan()
    give_data(Ingredient.objects.all())
    return sp


@pytest.fixture
def deps(sp):
    return CallieDeps(household=sp.household, actor=sp.household.owner)


def page(client, sp, eater):
    client.force_login(sp.household.owner)
    return client.get(URL, {"week": WEEK, "eater": eater}).context


def macros(values):
    return {
        "kcal": values.kcal_shown,
        **{f"{key}_g": grams for key, grams in values.grams_shown.items()},
        "percent": values.percents_shown,
    }


def test_it_is_a_read_tool():
    assert callie_tools.tools["read_nutrition"].metadata == {"read_only": True}


@pytest.mark.parametrize("partial", [False, True])
def test_the_numbers_match_the_page(client, sp, deps, partial):
    if partial:
        # One ingredient loses its values, so the meals using it drop out with a note.
        line = sp.plan.meals.first().recipe_version.ingredients.first()
        Ingredient.objects.filter(pk=line.ingredient_id).update(**NO_DATA)
    data = call(nutrition_tools.read_nutrition, deps, week=WEEK).data
    assert (data["week"], data["week_start"], data["week_end"]) == (
        "Dec 14–20",
        "2026-12-14",
        "2026-12-20",
    )
    for eater in data["eaters"]:
        shown = page(client, sp, str(eater["member_id"]))
        assert shown["state"] == "ready"
        assert eater["daily_average"] == macros(shown["average"])
        assert [
            {"date": day["date"], "kcal": day["kcal"], **{k: day[k] for k in GRAMS}}
            for day in eater["days"]
        ] == [
            {
                "date": bar["date"].isoformat(),
                "kcal": bar["kcal"],
                **{f"{row['key']}_g": row["grams"] for row in bar["segments"]},
            }
            for bar in shown["chart"]
            if bar["counted"]
        ]
        assert [(row["title"], row["kcal"]) for row in eater["highest_in_calories"]] == [
            (row["version"].title, row["kcal"]) for row in shown["top"][: nutrition_tools.MAX_TOP]
        ]
        assert eater.get("note", "") == shown["partial_note"]

    everyone = page(client, sp, "everyone")
    assert data["everyone"]["daily_average"] == macros(everyone["average"])
    assert [eater["daily_average"]["kcal"] for eater in data["eaters"]] == [
        row["kcal"] for row in everyone["eater_rows"]
    ]
    assert [row["kcal"] for row in data["everyone"]["highest_in_calories"]] == [
        row["kcal"] for row in everyone["top"][: nutrition_tools.MAX_TOP]
    ]
    assert data["everyone"].get("note", "") == everyone["partial_note"]
    assert "days" not in data["everyone"]
    assert bool(everyone["partial_note"]) == partial
    if partial:
        assert everyone["partial_note"].startswith("Counts ")


def test_one_eater(sp, deps):
    data = call(nutrition_tools.read_nutrition, deps, week=WEEK, member_id=JO).data
    assert [(eater["eater"], eater["name"]) for eater in data["eaters"]] == [("You", "Jo")]
    assert "everyone" not in data


def test_another_households_eater_is_refused(deps):
    stranger = HouseholdMember.objects.create(household=make_household("other"), name="Sam")
    error = refused(nutrition_tools.read_nutrition, deps, week=WEEK, member_id=stranger.pk)
    assert error["error"] == "not_found"


@pytest.mark.parametrize("week", ["next week", "2026-13-01", "0001-01-01", "9999-12-31"])
def test_bad_dates_are_refused(deps, week):
    assert refused(nutrition_tools.read_nutrition, deps, week=week)["error"] == "invalid"


def test_any_day_reads_its_monday_week(deps):
    assert call(nutrition_tools.read_nutrition, deps, week="2026-12-17").data["week_start"] == WEEK


def test_missing_data_and_empty_weeks_say_so(sp, deps):
    assert (
        call(nutrition_tools.read_nutrition, deps, week="2027-03-01").data["note"]
        == "Nothing planned this week."
    )
    newcomer = HouseholdMember.objects.create(household=sp.household, name="Zed")
    data = call(nutrition_tools.read_nutrition, deps, week=WEEK, member_id=newcomer.pk).data
    assert data["eaters"][0]["note"] == "Not on any meals this week."
    assert data["eaters"][0]["daily_average"] is None

    Ingredient.objects.update(**NO_DATA)
    data = call(nutrition_tools.read_nutrition, deps, week=WEEK).data
    assert data["note"] == "No nutrition data for this week yet."
    assert "eaters" not in data


def test_a_read_scope_token_can_call_it(client, sp, settings):
    settings.MCP_RESOURCE_URL = RESOURCE
    settings.SITE_URL = "http://localhost:8000"
    cache.clear()
    token = give_token(sp.household.owner, scope="read")
    tools = tool_list(client, token)
    assert tools["read_nutrition"]["annotations"]["readOnlyHint"] is True
    result = mcp_call(client, token, "read_nutrition", {"week": WEEK, "member_id": JO})
    assert result["structuredContent"]["data"]["eaters"][0]["name"] == "Jo"
    cache.clear()
