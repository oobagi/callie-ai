"""Planner: one cook day per date across plans (#194), and Remove from planner (#195)."""

import datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import Household
from planning.models import ChangeSource, Meal, MealPlan, PlanState, ShoppingItem
from planning.services.edits import Actor
from planning.services.placement import apply_placement, preview_placement
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from planning.views import _toasts
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
MONDAY = SAMPLE_SUNDAY + DAY  # Dec 14
FRIDAY = SAMPLE_SUNDAY + 5 * DAY  # Dec 18, the sample plan's second cook day
NEXT_FRIDAY = FRIDAY + 7 * DAY  # Dec 25
LA = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def sp():
    plan = sample_plan()
    rebuild_prep(plan.plan)  # the fixture has inputs only: build batches, prep, and shopping
    rebuild_shopping(plan.plan)
    return plan


@pytest.fixture
def owner(sp, client):
    client.force_login(sp.household.owner)
    return client


def at(day, hour=9):
    moment = datetime.datetime.combine(day, datetime.time(hour), tzinfo=LA)
    return mock.patch("django.utils.timezone.now", return_value=moment)


def place(sp, slug, date, slot):
    """A recipe placed on its own: a one-meal dated plan, like Add a meal."""
    actor = Actor(sp.household.owner, ChangeSource.MANUAL)
    preview = preview_placement(sp.household, sp.versions[slug], date, slot)
    return apply_placement(preview, {}, actor)


def planner(client, date):
    with at(MONDAY):
        response = client.get(reverse("planning:planner"), {"date": date.isoformat()})
    assert response.status_code == 200
    return response, response.content.decode()


def remove(client, meal, **extra):
    data = {"revision": meal.plan.revision, "next": reverse("planning:planner"), **extra}
    with at(MONDAY):
        return client.post(reverse("planning:meal_remove", args=[meal.pk]), data)


# ---------- #194: one cook day per date ----------


def test_separately_placed_recipes_on_one_date_share_one_cook_day(sp, owner):
    eggs = place(sp, "black-bean-quesadillas", NEXT_FRIDAY, "lunch")
    soup = place(sp, "red-lentil-soup", NEXT_FRIDAY, "dinner")
    chili = place(sp, "turkey-chili", NEXT_FRIDAY + DAY, "dinner")

    response, html = planner(owner, NEXT_FRIDAY)
    days = {day.date: day for day in response.context["days"]}
    cook = days[NEXT_FRIDAY].cook
    titles = [recipe.title for recipe in cook.recipes]
    assert titles == ["Black bean quesadillas", "Red lentil soup"]
    # Total time is each plan's prep counted once, and matches the recipes' times.
    assert cook.minutes == sum(recipe.minutes for recipe in cook.recipes)
    assert cook.minutes > 0
    assert len(cook.steps) == sum(recipe.steps for recipe in cook.recipes)
    # A different prep date keeps its own cook day with only its recipe.
    assert [r.title for r in days[NEXT_FRIDAY + DAY].cook.recipes] == ["Turkey chili"]
    # One chip per cook day; Friday's card lists both recipes.
    assert html.count('class="cook-chip"') == 2
    assert 'aria-label="Recipes to cook"' in html
    assert "Black bean quesadillas</span>" in html
    # Eating dates don't move.
    for plan, date in [(eggs, NEXT_FRIDAY), (soup, NEXT_FRIDAY), (chili, NEXT_FRIDAY + DAY)]:
        assert list(plan.meals.values_list("date", flat=True)) == [date]
        assert plan.cook_dates == [date]


def test_cook_day_card_counts_a_shared_batch_once(sp, owner):
    # Sunday's rice feeds Sunday's and Monday's bowls: one rice batch, steps listed once.
    response, _ = planner(owner, SAMPLE_SUNDAY)
    cook = next(d.cook for d in response.context["days"] if d.date == SAMPLE_SUNDAY)
    rice = [recipe for recipe in cook.recipes if recipe.title == "Steamed white rice"]
    assert len(rice) == 1
    batches = sp.plan.batches.filter(cook_date=SAMPLE_SUNDAY, recipe_version__title=rice[0].title)
    assert batches.count() == 1
    assert rice[0].steps == batches.get().recipe_version.steps.count()
    assert len(cook.shown_recipes) == 4
    assert cook.more_recipes == len(cook.recipes) - 4


def test_phone_shows_a_selected_cook_days_row(sp, owner):
    place(sp, "black-bean-quesadillas", NEXT_FRIDAY, "lunch")
    place(sp, "red-lentil-soup", NEXT_FRIDAY, "dinner")
    response, html = planner(owner, NEXT_FRIDAY)
    # One compact row for the date (#206), counting both recipes, and it opens Prep.
    assert html.count('class="day-cook"') == 1
    prep = f"{reverse('planning:prep')}?date={NEXT_FRIDAY.isoformat()}"
    assert f'<a class="day-cook" href="{prep}">' in html
    cook = response.context["selected_day"].cook
    assert len(cook.recipes) >= 2
    assert f'<span class="day-cook__meta">{len(cook.recipes)}&nbsp;recipes · ' in html


# ---------- #195: Remove from planner ----------


def test_menu_and_warning_popup_offer_remove(sp, owner):
    _, html = planner(owner, FRIDAY)
    chili = sp.plan.meals.get(date=FRIDAY, slot="dinner")
    assert "Remove from planner" in html
    assert f'form="meal-remove-{chili.pk}"' in html
    assert reverse("planning:meal_remove", args=[chili.pk]) in html


def test_week_grid_chips_have_the_meal_menu(sp, owner):
    """#237: Remove from planner sits on each chip in the desktop week grid too."""
    _, html = planner(owner, MONDAY)
    week = sp.plan.meals.filter(date__gte=MONDAY)
    assert html.count('class="meal-chip__more"') == week.count()
    for meal in week:
        # One hidden form per meal serves both the grid's and the day list's menus.
        assert html.count(f'id="meal-remove-{meal.pk}"') == 1


def test_week_grid_lines_up_by_slot(sp, owner):
    """#237: one grid row per slot the week uses, so chips line up across days."""
    response, html = planner(owner, MONDAY)
    days = response.context["days"]
    # Lunch, dinner, and snack (no breakfast this week), under Friday's cook day row.
    assert response.context["week_has_cook"]
    assert response.context["week_rows"] == 4
    assert 'style="--week-rows: 4;"' in html
    monday, tuesday = days[0], days[1]
    assert [[i.meal.slot for i in cell] for cell in monday.cells] == [
        ["lunch"],
        ["dinner"],
        ["snack"],
    ]
    assert [[i.meal.slot for i in cell] for cell in tuesday.cells] == [["lunch"], ["dinner"], []]
    assert all(len(day.cells) == 3 for day in days)


def test_removing_a_meal_lowers_its_shopping_amounts(sp, owner):
    def amounts():
        return {
            (item.ingredient_id, item.cook_date): item.amount
            for item in ShoppingItem.objects.filter(plan=sp.plan, ingredient__isnull=False)
        }

    before = amounts()
    remove(owner, sp.meals["vegetables_third"])  # Tue dinner, from Sunday's batch
    after = amounts()

    assert after != before
    assert set(after) <= set(before)
    assert all(after[key] <= before[key] for key in after)
    assert any(key not in after or after[key] < before[key] for key in before)


def test_removing_one_date_keeps_the_rest(sp, owner):
    plan = sp.plan
    meal = sp.meals["vegetables_third"]  # Tue dinner
    count = plan.meals.count()
    template_meals = plan.source_template.meals.count()

    response = remove(owner, meal)

    assert response.status_code == 302
    assert not Meal.objects.filter(pk=meal.pk).exists()
    plan.refresh_from_db()
    assert plan.meals.count() == count - 1
    assert plan.state == PlanState.UPCOMING
    assert plan.source_template.meals.count() == template_meals  # the saved plan is untouched
    assert plan.cook_dates == [SAMPLE_SUNDAY, FRIDAY]


def test_shared_batch_keeps_feeding_other_meals(sp, owner):
    rice = sp.plan.batches.get(cook_date=SAMPLE_SUNDAY, recipe_version__title="Steamed white rice")
    before = rice.amount

    remove(owner, sp.meals["rice_600"])  # Sunday's bowl; Monday's bowl still needs rice

    rice = sp.plan.batches.get(cook_date=SAMPLE_SUNDAY, recipe_version__title="Steamed white rice")
    assert 0 < rice.amount < before
    sp.plan.refresh_from_db()
    assert SAMPLE_SUNDAY in sp.plan.cook_dates


def test_last_meals_of_a_cook_day_drop_it_and_its_shopping(sp, owner):
    plan = sp.plan
    assert ShoppingItem.objects.filter(plan=plan, cook_date=FRIDAY).exists()
    for meal in plan.meals.filter(date__gte=FRIDAY).order_by("date", "slot"):
        meal.plan.refresh_from_db()
        remove(owner, meal)
    plan.refresh_from_db()
    assert plan.cook_dates == [SAMPLE_SUNDAY]
    assert not plan.batches.filter(cook_date=FRIDAY).exists()
    assert not ShoppingItem.objects.filter(plan=plan, cook_date=FRIDAY).exists()
    _, html = planner(owner, FRIDAY)
    assert 'class="cook-chip"' not in html  # Friday was this week's only cook day


def test_undo_puts_the_meal_and_its_cook_day_back(sp, owner):
    plan = sp.plan
    friday = list(plan.meals.filter(date__gte=FRIDAY))
    for meal in friday[:-1]:
        meal.plan.refresh_from_db()
        remove(owner, meal)
    last = friday[-1]
    last.plan.refresh_from_db()
    response = remove(owner, last)
    toast = _toasts(response.wsgi_request)
    plan.refresh_from_db()
    assert plan.cook_dates == [SAMPLE_SUNDAY]
    assert toast[-1].action == "Undo"
    assert toast[-1].text == f"Removed {last.recipe_version.title} from the planner"

    with at(MONDAY):
        owner.post(toast[-1].url, {"revision": toast[-1].revision, "undo": "1"})
    plan.refresh_from_db()
    assert plan.cook_dates == [SAMPLE_SUNDAY, FRIDAY]
    assert plan.meals.filter(pk=last.pk).exists()
    assert plan.batches.filter(cook_date=FRIDAY).exists()


def test_last_meal_of_a_single_recipe_takes_the_plan_off_and_undo_restores(sp, owner):
    solo = place(sp, "black-bean-quesadillas", NEXT_FRIDAY, "lunch")
    meal = solo.meals.get()
    assert ShoppingItem.objects.filter(plan=solo).exists()

    response = remove(owner, meal)

    solo.refresh_from_db()
    assert solo.state == PlanState.REMOVED
    assert not solo.batches.exists()
    assert not ShoppingItem.objects.filter(plan=solo).exists()
    _, html = planner(owner, NEXT_FRIDAY)
    assert f'data-meal-id="{meal.pk}"' not in html
    assert 'class="cook-chip"' not in html  # no orphaned cook day

    toast = _toasts(response.wsgi_request)[-1]
    assert toast.url == reverse("planning:restore_plan", args=[solo.pk])
    with at(MONDAY):
        owner.post(toast.url, {"revision": toast.revision, "undo": "1"})
    solo.refresh_from_db()
    assert solo.state == PlanState.UPCOMING
    assert solo.meals.get().pk == meal.pk
    assert solo.batches.exists()
    assert ShoppingItem.objects.filter(plan=solo).exists()
    assert not solo.changes.filter(summary="Removed from the calendar").exists()


def test_restore_refuses_a_stale_or_unremoved_plan(sp, owner):
    solo = place(sp, "black-bean-quesadillas", NEXT_FRIDAY, "lunch")
    remove(owner, solo.meals.get())
    solo.refresh_from_db()
    url = reverse("planning:restore_plan", args=[solo.pk])
    owner.post(url, {"revision": solo.revision - 1})
    solo.refresh_from_db()
    assert solo.state == PlanState.REMOVED  # stale revision: nothing changes
    owner.post(url, {"revision": solo.revision})
    owner.post(url, {"revision": solo.revision + 1})  # already back: refused, no error page
    solo.refresh_from_db()
    assert solo.state == PlanState.UPCOMING


def test_stale_revision_changes_nothing(sp, owner):
    meal = sp.meals["vegetables_third"]
    remove(owner, meal, revision=meal.plan.revision - 1)
    assert Meal.objects.filter(pk=meal.pk).exists()


def test_another_household_cannot_remove_or_restore(sp, client):
    other = get_user_model().objects.create_user(username="other", email="other@example.com")
    Household.objects.create(owner=other, name="Other", onboarding_step="done")
    client.force_login(other)
    meal = sp.meals["vegetables_third"]
    assert remove(client, meal).status_code == 404
    url = reverse("planning:restore_plan", args=[sp.plan.pk])
    assert client.post(url, {"revision": sp.plan.revision}).status_code == 404
    assert Meal.objects.filter(pk=meal.pk).exists()


def test_remove_needs_post(sp, owner):
    meal = sp.meals["vegetables_third"]
    response = owner.get(reverse("planning:meal_remove", args=[meal.pk]))
    assert response.status_code == 405
    assert MealPlan.objects.get(pk=sp.plan.pk).meals.filter(pk=meal.pk).exists()


# ---------- Undo only brings back its own removal ----------


def test_undo_refuses_every_other_removal(sp, owner):
    from planning.services.edits import EditError
    from planning.services.placement import remove_plan, restore_plan

    actor = Actor(sp.household.owner, ChangeSource.MANUAL)
    solo = place(sp, "black-bean-quesadillas", NEXT_FRIDAY, "lunch")
    remove_plan(solo, actor)  # the plan page's Remove, a placement Undo, a skip, or Callie
    with pytest.raises(EditError):
        restore_plan(solo, solo.revision, actor)
    url = reverse("planning:restore_plan", args=[solo.pk])
    response = owner.post(url, {"revision": solo.revision}, follow=True)
    assert response.status_code == 200
    assert "This plan can&#x27;t be put back." in response.content.decode()
    solo.refresh_from_db()
    assert solo.state == PlanState.REMOVED


def test_undo_refuses_a_rotation_week_skipped_since(sp, owner):
    from planning.services.edits import EditError
    from planning.services.placement import remove_meal, restore_plan
    from rotation.models import Rotation, RotationEntry
    from rotation.services.edits import skip_week, unskip_week
    from rotation.services.placement import place_due_weeks

    started = datetime.date(2026, 12, 21)
    rotation = Rotation.objects.create(household=sp.household, is_on=True, started_on=started)
    RotationEntry.objects.create(rotation=rotation, position=0, template=sp.template)
    [run] = place_due_weeks(rotation, MONDAY)
    week = run.meal_plan
    actor = Actor(sp.household.owner, ChangeSource.MANUAL)
    for meal in list(week.meals.all()):
        week.refresh_from_db()
        removal = remove_meal(meal, week.revision, actor)
    assert removal.whole_plan
    week.refresh_from_db()

    skip_week(rotation, started, today=MONDAY)  # already off the planner: no confirm needed
    with pytest.raises(EditError, match="skipped on your rotation"):
        restore_plan(week, week.revision, actor)
    response = owner.post(
        reverse("planning:restore_plan", args=[week.pk]), {"revision": week.revision}, follow=True
    )
    assert "That week was skipped on your rotation" in response.content.decode()

    unskip_week(rotation, started, today=MONDAY)
    live = MealPlan.objects.filter(start_date=started).exclude(state=PlanState.REMOVED)
    assert live.count() == 1
    week.refresh_from_db()
    with pytest.raises(EditError):  # the week was placed again as a new plan
        restore_plan(week, week.revision, actor)
    assert live.count() == 1


def test_undo_of_a_rotation_week_still_on_its_run_works(sp):
    from planning.services.placement import remove_meal, restore_plan
    from rotation.models import Rotation, RotationEntry
    from rotation.services.placement import place_due_weeks

    rotation = Rotation.objects.create(
        household=sp.household, is_on=True, started_on=datetime.date(2026, 12, 21)
    )
    RotationEntry.objects.create(rotation=rotation, position=0, template=sp.template)
    [run] = place_due_weeks(rotation, MONDAY)
    week = run.meal_plan
    actor = Actor(sp.household.owner, ChangeSource.MANUAL)
    for meal in list(week.meals.all()):
        week.refresh_from_db()
        remove_meal(meal, week.revision, actor)
    week.refresh_from_db()
    restore_plan(week, week.revision, actor)
    assert week.state == PlanState.UPCOMING


def test_undo_after_an_eater_left_shows_a_message_not_an_error(sp, owner):
    solo = place(sp, "black-bean-quesadillas", NEXT_FRIDAY, "lunch")
    meal = solo.meals.get()
    max_ = sp.members["max"]
    meal.eaters.set([max_])
    remove(owner, meal)
    solo.refresh_from_db()
    max_.delete()  # the only eater leaves the household before Undo

    url = reverse("planning:restore_plan", args=[solo.pk])
    response = owner.post(url, {"revision": solo.revision}, follow=True)
    assert response.status_code == 200
    assert "Can&#x27;t undo" in response.content.decode()
    solo.refresh_from_db()
    assert solo.state == PlanState.REMOVED


def test_cook_day_rows_are_per_recipe_version_not_title():
    # A household copy and the catalog original can share a title; they stay separate rows.
    from types import SimpleNamespace

    from planning.services.prep import PrepDay
    from planning.views import CookDay

    def item(pk, minutes):
        version = SimpleNamespace(pk=pk, title="Red lentil soup")
        step = SimpleNamespace(text="Simmer", active_minutes=minutes, hands_off_minutes=0)
        return SimpleNamespace(
            batch=SimpleNamespace(recipe_version=version),
            step=step,
            active_min=minutes,
            hands_off_min=0,
        )

    cook = CookDay(NEXT_FRIDAY)
    cook.add(PrepDay(tasks=[item(1, 10), item(1, 5)]))
    cook.add(PrepDay(tasks=[item(2, 7)]))
    assert [(r.version_id, r.steps, r.minutes) for r in cook.recipes] == [(1, 2, 15), (2, 1, 7)]
    assert cook.minutes == 22
