"""Planner Today and Calendar (#35) on the sample plan (Sun Dec 13 to Sat Dec 19, 2026)."""

import datetime
import html as html_lib
import json
import re
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import Household
from ai.models import GenerationRun, RunKind, RunState
from catalog.models import RecipeVersion
from planning.models import Meal, MealPlan, PlanState, PrepTask, ShoppingItem
from planning.services.shopping import household_shopping, rebuild_shopping, set_item_checked
from planning.views import _eaters_label, _plan_bars
from rotation.models import Rotation, RotationRun, RunResult
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

MONDAY = SAMPLE_SUNDAY + datetime.timedelta(days=1)  # Dec 14
TUESDAY = MONDAY + datetime.timedelta(days=1)
LA = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def sp():
    return sample_plan()


@pytest.fixture
def owner(sp, client):
    client.force_login(sp.household.owner)
    return client


def at(day, hour=9):
    """Patch "now" to `hour` o'clock on `day` in the sample household's zone (LA)."""
    moment = datetime.datetime.combine(day, datetime.time(hour), tzinfo=LA)
    return mock.patch("django.utils.timezone.now", return_value=moment)


def page(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return response, response.content.decode()


def test_today_shows_the_days_meals_in_household_time(sp, owner):
    # 07:30 UTC on Dec 15 is still Dec 14 in Los Angeles.
    utc = datetime.datetime(2026, 12, 15, 7, 30, tzinfo=datetime.UTC)
    with mock.patch("django.utils.timezone.now", return_value=utc):
        response, html = page(owner, reverse("planning:planner"))
    assert response.context["selected"] == MONDAY
    assert response.context["week_label"] == "Dec 14–20"
    slots = [item.meal.slot for item in response.context["selected_day"].meals]
    assert slots == ["lunch", "dinner", "snack"]  # slot order, not alphabetical
    assert "Planner" in html


def test_date_param_picks_a_day(sp, owner):
    with at(MONDAY):
        response, _ = page(owner, reverse("planning:planner") + "?date=2026-12-17")
    assert response.context["selected"] == datetime.date(2026, 12, 17)
    assert response.context["selected_word"] == "Thursday"


def test_bad_date_falls_back_to_today(sp, owner):
    with at(MONDAY):
        response, _ = page(owner, reverse("planning:planner") + "?date=not-a-date")
    assert response.context["selected"] == MONDAY


@pytest.mark.parametrize("value", ["0001-01-01", "9999-12-31"])
def test_dates_at_the_edge_of_the_calendar_fall_back_to_today(sp, owner, value):
    for name, param in [("planning:planner", "date"), ("planning:calendar", "week")]:
        with at(MONDAY):
            response, _ = page(owner, f"{reverse(name)}?{param}={value}")
        assert response.context["selected"] == MONDAY


def test_calendar_moves_by_week(sp, owner):
    with at(MONDAY):
        response, _ = page(owner, reverse("planning:calendar") + "?week=2026-12-23")
    assert response.context["selected"] == datetime.date(2026, 12, 21)
    assert response.context["week_word"] == "Next week"
    assert "week=2026-12-14" in response.context["prev_week_url"]
    with at(MONDAY):
        response, _ = page(owner, reverse("planning:calendar") + "?week=2026-12-16")
    assert response.context["selected"] == MONDAY  # this week keeps today selected


def test_reloading_changes_nothing(sp, owner):
    def snapshot():
        plans = list(MealPlan.objects.values_list("pk", "revision", "updated_at", "state"))
        return (
            plans,
            Meal.objects.count(),
            PrepTask.objects.count(),
            ShoppingItem.objects.count(),
            sp.plan.batches.count(),
        )

    before = snapshot()
    with at(MONDAY):
        first = page(owner, reverse("planning:planner"))[1]
        second = page(owner, reverse("planning:planner"))[1]
    assert snapshot() == before
    strip = r'name="csrfmiddlewaretoken" value="[^"]+"|"x-csrftoken": "[^"]+"'
    assert re.sub(strip, "", first) == re.sub(strip, "", second)


def test_keep_both_clash_shows_both_meals(sp, owner):
    other = MealPlan.objects.create(
        household=sp.household, name="Extra", start_date=TUESDAY, days=1, cook_dates=[TUESDAY]
    )
    version = (
        RecipeVersion.objects.filter(household=None, sealed=True).first()
        or (sp.versions["steamed-rice"])
    )
    Meal.objects.create(plan=other, recipe_version=version, date=TUESDAY, slot="dinner")
    with at(MONDAY):
        response, html = page(owner, reverse("planning:planner") + "?date=2026-12-15")
    dinners = [i for i in response.context["selected_day"].meals if i.meal.slot == "dinner"]
    assert len(dinners) == 2
    assert all(item.clash for item in dinners)
    assert html.count("meal-chip--clash") == 2
    for item in dinners:
        assert f'data-meal-id="{item.meal.pk}"' in html


def test_two_snacks_from_one_plan_are_not_a_clash(sp, owner):
    version = sp.plan.meals.filter(date=TUESDAY).first().recipe_version
    sp.plan.meals.filter(date=TUESDAY, slot="snack").delete()
    for index in (0, 1):
        Meal.objects.create(
            plan=sp.plan, recipe_version=version, date=TUESDAY, slot="snack", slot_index=index
        )
    with at(MONDAY):
        response, html = page(owner, reverse("planning:planner") + "?date=2026-12-15")
    snacks = [i for i in response.context["selected_day"].meals if i.meal.slot == "snack"]
    assert len(snacks) == 2
    assert not any(item.clash for item in snacks)
    assert "meal-chip--clash" not in html


def test_removed_plans_are_left_out(sp, owner):
    sp.plan.state = PlanState.REMOVED
    sp.plan.save(update_fields=["state"])
    with at(MONDAY):
        response, html = page(owner, reverse("planning:planner"))
    assert response.context["week_is_empty"]
    assert "Nothing planned this week" in html


def test_no_meals_today_offers_navigation_and_placement(sp, owner):
    sp.plan.meals.filter(date=TUESDAY).delete()
    with at(TUESDAY):
        response, html = page(owner, reverse("planning:planner"))
    assert response.context["day_is_empty"]
    assert "Nothing to cook today" in html
    assert "Next up: lunch on Wed, Dec 16." not in html  # Wed has no lunch
    assert "Next up: dinner on Wed, Dec 16." in html
    place = reverse("planning:place")
    assert place == "/planner/place/"
    assert f'href="{place}?date=2026-12-15&amp;next=' in html
    # Date navigation: every day of the week and the week buttons stay on the page.
    assert html.count('class="week-strip__day') == 7
    assert response.context["prev_day_url"].endswith("date=2026-12-08")


def test_empty_week_keeps_the_strip_and_offers_a_plan(sp, owner):
    with at(datetime.date(2026, 12, 23)):
        response, html = page(owner, reverse("planning:planner"))
    assert response.context["week_is_empty"]
    assert "Nothing planned this week" in html
    assert html.count('class="week-strip__day') == 7
    assert html.count('class="week-strip__mark"') == 7  # the mark row keeps its space
    assert f'href="{reverse("planning:place")}?date=2026-12-23&amp;next=' in html


def strip_of(html):
    """The phone week strip's HTML."""
    return re.search(r'<nav class="week-strip".*?</nav>', html, re.S).group(0)


def strip_labels(html):
    """Each day's screen reader label, Monday first."""
    found = re.findall(r'<span class="visually-hidden">([^<]*)</span>', strip_of(html))
    return [html_lib.unescape(label) for label in found]


def test_week_strip_marks_the_selected_day(sp, owner):
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner") + "?date=2026-12-16")
    strip = strip_of(html)
    assert strip.count("is-selected") == 1
    assert strip.count('aria-current="date"') == 1
    assert strip.count("is-today") == 1
    labels = strip_labels(html)
    assert labels[0] == "Monday, December 14, today, 3 meals, 1 plan"
    assert labels[2] == "Wednesday, December 16, 2 meals, 1 plan"
    assert labels[6] == "Sunday, December 20"
    # Weekday and date sit together in one link.
    assert re.search(
        r'week-strip__weekday">Wed</span>\s*<span class="week-strip__date">16</span>', strip
    )


def test_week_strip_marks_meals_and_cook_days_without_flames_or_plan_chips(sp, owner):
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner"))
    strip = strip_of(html)
    assert strip.count("week-strip__mark--cook") == 1  # Friday
    assert strip.count("week-strip__mark--meals") == 5  # Mon to Thu, Sat
    assert strip.count('class="week-strip__mark"') == 1  # Sunday keeps the row, empty
    assert "Friday, December 18, cook day, 2 meals, 1 plan" in strip_labels(html)
    assert "flame" not in strip
    assert "plan-bar" not in strip
    assert "Sample week" not in strip


def test_selected_day_lists_its_plans_by_full_name(sp, owner):
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner"))
    url = reverse("planning:dated_plan", args=[sp.plan.pk])
    assert f'<a class="day-plans__plan" href="{url}">' in html
    assert '<span class="day-plans__name">Sample week</span>' in html
    assert '<span class="day-plans__range">Dec 13–19</span>' in html


def test_single_recipe_plans_on_adjacent_days(sp, owner):
    """Two one-day plans side by side: the strip stays plain; each day names its own plan."""
    friday, saturday = datetime.date(2026, 12, 25), datetime.date(2026, 12, 26)
    version = sp.versions["steamed-rice"]
    for name, day in [("Deviled eggs", friday), ("Baked ziti with spinach", saturday)]:
        plan = MealPlan.objects.create(
            household=sp.household, name=name, start_date=day, days=1, cook_dates=[day]
        )
        Meal.objects.create(plan=plan, recipe_version=version, date=day, slot="dinner")
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner") + "?date=2026-12-25")
    labels = strip_labels(html)
    assert labels[4] == "Friday, December 25, cook day, 1 meal, 1 plan"
    assert "selected" not in " ".join(labels)  # aria-current says it once
    assert labels[5] == "Saturday, December 26, cook day, 1 meal, 1 plan"
    assert "Deviled eggs" not in strip_of(html)
    assert '<span class="day-plans__name">Deviled eggs</span>' in html
    assert '<span class="day-plans__range">1 meal</span>' in html  # the header has the date
    assert "Baked ziti with spinach</span>" not in html.split('class="week-grid')[0]
    assert html.count('class="day-plans__name"') == 1
    # The cook day row opens Prep for the selected day.
    assert f'<a class="day-cook" href="{reverse("planning:prep")}?date=2026-12-25">' in html


def test_week_strip_labels_name_the_month_across_months(sp, owner):
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner") + "?date=2026-12-30")
    labels = strip_labels(html)
    assert labels[3] == "Thursday, December 31"
    assert labels[4] == "Friday, January 1"


def test_cook_day_without_steps_says_so(sp, owner):
    day = datetime.date(2026, 12, 20)  # in the sample week, after the sample plan ends
    MealPlan.objects.create(
        household=sp.household, name="Empty", start_date=day, days=1, cook_dates=[day]
    )
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner") + "?date=2026-12-20")
    assert '<span class="day-cook__meta">No prep steps yet</span>' in html
    assert '<span class="day-plans__range">0 meals</span>' in html


def test_today_cook_day_leaves_prep_to_the_summary(sp, owner):
    with at(SAMPLE_SUNDAY):
        _, html = page(owner, reverse("planning:planner"))
    assert "Start prep" in html
    assert 'class="day-cook"' not in html


def test_cook_day_shows_on_its_column(sp, owner):
    with at(MONDAY):
        response, html = page(owner, reverse("planning:planner"))
    days = {day.date: day for day in response.context["days"]}
    friday = datetime.date(2026, 12, 18)
    assert days[friday].cook is not None
    assert days[MONDAY].cook is None
    assert html.count('class="cook-chip"') == 1
    assert f"{reverse('planning:prep')}?date=2026-12-18" in html


def test_callie_context_is_set(sp, owner):
    with at(MONDAY):
        response, html = page(owner, reverse("planning:planner"))
    context = response.context["callie_context"]
    assert context["page"] == "planner"
    assert context["date"] == "2026-12-14"
    assert context["plan_ids"] == [sp.plan.pk]
    assert set(context["meal_ids"]) == set(
        sp.plan.meals.filter(date=MONDAY).values_list("pk", flat=True)
    )
    found = re.search(r'<script id="callie-context" type="application/json">(.*?)</script>', html)
    assert json.loads(found.group(1)) == context


def test_summary_counts_items_left_to_buy(sp, owner):
    rebuild_shopping(sp.plan)
    friday = datetime.date(2026, 12, 18)
    lines = household_shopping(sp.household, MONDAY, friday, with_custom=False).lines
    set_item_checked(sp.household, lines[0].item_ids, True)
    with at(MONDAY):
        response, html = page(owner, reverse("planning:planner"))
    assert response.context["shop_count"] == len(lines) - 1
    assert f">{len(lines) - 1} items</a> to buy before" in html
    assert "Friday's cook day" in html
    assert reverse("planning:shopping") in html


def test_summary_links_a_waiting_rotation_draft(sp, owner):
    rotation = Rotation.objects.create(household=sp.household)
    week = MONDAY + datetime.timedelta(days=7)
    ai_run = GenerationRun.objects.create(
        household=sp.household, kind=RunKind.ROTATION, state=RunState.READY, week_start=week
    )
    run = RotationRun.objects.create(
        rotation=rotation, week_start=week, result=RunResult.DRAFT_WAITING, generation_run=ai_run
    )
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner"))
    assert "Next week&#x27;s draft is" in html
    assert f'href="{reverse("rotation:review", args=[run.pk])}">ready to review' in html


def test_summary_on_cook_day_offers_prep(sp, owner):
    with at(SAMPLE_SUNDAY):
        response, html = page(owner, reverse("planning:planner"))
    assert response.context["cook_today"] is not None
    assert "Today is cook day." in html
    assert "Start prep" in html
    assert "img/callie-cooking" in html
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner"))
    assert "img/callie-cooking" not in html


def test_up_next_is_the_next_meal_by_household_time(sp, owner):
    with at(MONDAY, hour=16):
        response, _ = page(owner, reverse("planning:planner"))
    assert response.context["up_next"].meal.slot == "dinner"
    with at(MONDAY, hour=22):
        response, _ = page(owner, reverse("planning:planner"))
    assert response.context["up_next"].meal.slot == "snack"


def test_eaters_show_only_when_not_everyone(sp):
    members = list(sp.household.members.all())
    jo, max_, lily = sp.members["jo"], sp.members["max"], sp.members["lily"]
    you = jo.pk
    assert _eaters_label(members, members, you) == ""
    assert _eaters_label([], members, you) == ""
    assert _eaters_label([jo], members, you) == "Just you"
    assert _eaters_label([lily], members, you) == "Lily only"
    assert _eaters_label([max_, jo], members, you) == "You and Max"
    # Signed in as Max, Jo is a name and Max is you (#242).
    assert _eaters_label([max_, jo], members, max_.pk) == "You and Jo"


def test_plan_bar_covers_only_its_days(sp):
    week = MONDAY, MONDAY + datetime.timedelta(days=6)
    (bar,) = _plan_bars([sp.plan], *week)
    # Sun Dec 13 to Sat Dec 19: starts last week, ends Saturday.
    assert (bar.column, bar.span) == (1, 6)
    assert bar.from_last_week and not bar.into_next_week


def test_plan_bars_side_by_side_and_overlapping(sp):
    household = sp.household
    week = MONDAY, MONDAY + datetime.timedelta(days=6)

    def plan(name, start, days):
        return MealPlan(household=household, name=name, start_date=start, days=days, pk=0)

    first = plan("Weeknight bowls", MONDAY, 3)
    first.pk = 900001
    second = plan("Weekend", MONDAY + datetime.timedelta(days=4), 3)
    second.pk = 900002
    bars = _plan_bars([second, first], *week)
    assert [(b.plan.name, b.column, b.span) for b in bars] == [
        ("Weeknight bowls", 1, 3),
        ("Weekend", 5, 3),
    ]

    overlap = plan("Batch Thursday", MONDAY + datetime.timedelta(days=1), 4)
    overlap.pk = 900003
    bars = _plan_bars([first, overlap], *week)
    assert len(bars) == 1
    assert [o["plan"].name for o in bars[0].overlaps] == ["Batch Thursday"]
    assert bars[0].overlaps[0]["offset"] == 1


def test_overlapping_plan_shows_plus_one(sp, owner):
    MealPlan.objects.create(
        household=sp.household, name="Batch Thursday", start_date=TUESDAY, days=3, cook_dates=[]
    )
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner"))
    assert html.count(">+1</button>") == 1  # desktop grid only
    with at(MONDAY):
        _, html = page(owner, reverse("planning:planner") + "?date=2026-12-15")
    # The phone lists both plans on a day they share.
    assert '<span class="day-plans__name">Sample week</span>' in html
    assert '<span class="day-plans__name">Batch Thursday</span>' in html
    assert ">Plans</h2>" in html
    assert "This week's plans" in html


def test_another_households_plan_page_is_404(sp, client):
    other = get_user_model().objects.create_user(username="other", email="other@example.com")
    Household.objects.create(owner=other, name="Other", onboarding_step="done")
    client.force_login(other)
    assert client.get(reverse("planning:dated_plan", args=[sp.plan.pk])).status_code == 404
    with at(MONDAY):
        response, _ = page(client, reverse("planning:planner"))
    assert response.context["week_is_empty"]


def test_planner_needs_login(client):
    response = client.get(reverse("planning:planner"))
    assert response.status_code == 302
