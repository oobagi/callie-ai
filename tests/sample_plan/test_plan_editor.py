"""The plan page editor, Undo, and History (#37)."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import Household, HouseholdMember
from planning.models import ChangeSource, Meal, MealPlan, PlanState, PlanTemplate
from planning.services.edits import Actor, ChangeServings, apply_edit
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db

STALE = "Plan changed, redo the edit."


@pytest.fixture
def sp(client):
    sp = sample_plan()
    client.force_login(sp.household.owner)
    return sp


def _dated(sp, name="", *args):
    return reverse(f"planning:dated_plan{'_' + name if name else ''}", args=[sp.plan.pk, *args])


def _meal_url(sp, meal, action):
    return reverse("planning:dated_plan_meal", args=[sp.plan.pk, meal.pk, action])


def _revision(sp):
    sp.plan.refresh_from_db()
    return sp.plan.revision


def _text(response):
    return response.content.decode()


def _toasts(response):
    return [toast.text for toast in response.context["toasts"]] if response.context else []


# ---------- Page ----------


def test_dated_plan_page_shows_dates_edit_bar_and_meal_menus(client, sp):
    page = _text(client.get(_dated(sp)))
    assert "Sunday" in page and "Dec 13" in page
    assert "No changes since it was placed" in page
    assert "Save to library" in page and "Remove Sample week?" in page
    meal = sp.meals["rice_600"]
    for action in ("recipe", "servings", "eaters", "move"):
        assert _meal_url(sp, meal, action) in page
    assert f'id="meal-delete-{meal.pk}"' in page
    # A fridge-life warning offers its fix: a cook day, with the suggested day picked.
    assert f"{_dated(sp, 'cook_day')}?day=2026-12-15" in page and "Fridge life" in page


def test_saved_plan_page_has_the_same_meal_menus(client, sp):
    meal = sp.template.meals.first()
    page = _text(client.get(reverse("planning:plan", args=[sp.template.pk])))
    assert reverse("planning:plan_meal", args=[sp.template.pk, meal.pk, "servings"]) in page
    assert "Day 1" in page


def test_another_households_plan_and_edits_are_404(client, sp):
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=user, name="Other")
    HouseholdMember.objects.create(household=household, name="Sam", is_owner=True)
    client.force_login(user)
    meal = sp.meals["rice_600"]
    assert client.get(_dated(sp)).status_code == 404
    assert client.get(_meal_url(sp, meal, "servings")).status_code == 404
    data = {"revision": "1", "servings": "4"}
    assert client.post(_meal_url(sp, meal, "servings"), data).status_code == 404
    assert client.post(_meal_url(sp, meal, "delete"), {"revision": "1"}).status_code == 404
    assert client.post(_dated(sp, "remove")).status_code == 404
    assert client.post(_dated(sp, "save")).status_code == 404
    assert client.post(_dated(sp, "undo"), {"revision": "1"}).status_code == 404
    assert Meal.objects.filter(pk=meal.pk).exists() and _revision(sp) == 1


def test_a_meal_from_another_plan_is_404(client, sp):
    other = MealPlan.objects.create(
        household=sp.household, start_date=datetime.date(2027, 1, 4), days=1
    )
    meal = Meal.objects.create(
        plan=other,
        recipe_version=sp.versions["red-lentil-soup"],
        date=other.start_date,
        slot="lunch",
    )
    url = reverse("planning:dated_plan_meal", args=[sp.plan.pk, meal.pk, "servings"])
    assert client.get(url).status_code == 404


# ---------- Popups ----------


def test_popups_load_as_dialog_or_sheet_with_htmx(client, sp):
    url = _meal_url(sp, sp.meals["rice_600"], "servings")
    dialog = _text(client.get(url, {"as": "dialog"}, HTTP_HX_REQUEST="true"))
    sheet = _text(client.get(url, {"as": "sheet"}, HTTP_HX_REQUEST="true"))
    assert 'class="modal fade dialog plan-edit' in dialog and "<html" not in dialog
    assert 'class="offcanvas offcanvas-bottom sheet plan-edit' in sheet
    # Without script the same URL is a page with the form.
    page = _text(client.get(url))
    assert "<html" in page and 'id="plan-edit-form"' in page


def test_servings_popup_shows_what_the_eaters_make(client, sp):
    page = _text(client.get(_meal_url(sp, sp.meals["rice_600"], "servings")))
    assert "Makes 3 servings (Jo 1, Max 1½, Lily ½)" in page
    assert "Chicken and vegetable rice bowl · Sun, Dec 13 dinner" in page


# ---------- Edits ----------


def test_servings_edit_applies_now_and_recalculates(client, sp):
    meal = sp.meals["rice_600"]
    response = client.post(
        _meal_url(sp, meal, "servings"), {"revision": "1", "servings": "4½"}, follow=True
    )
    meal.refresh_from_db()
    assert meal.servings_override == Decimal("4.5")
    assert _revision(sp) == 2
    # The dated plan's batches and shopping lines were rebuilt.
    assert sp.plan.batches.exists() and sp.plan.shopping_items.exists()
    assert "Set Sun Dec 13 dinner to 4.5 servings" in _toasts(response)
    page = _text(response)
    assert "1 change since it was placed" in page
    assert reverse("planning:dated_plan_undo", args=[sp.plan.pk]) in page


def test_servings_equal_to_the_eaters_total_follows_the_eaters(client, sp):
    meal = sp.meals["rice_600"]
    apply_edit(sp.plan, ChangeServings(meal, 5), 1, Actor(sp.household.owner, ChangeSource.MANUAL))
    client.post(_meal_url(sp, meal, "servings"), {"revision": "2", "servings": "3"})
    meal.refresh_from_db()
    assert meal.servings_override is None


def test_a_bad_amount_keeps_the_form(client, sp):
    meal = sp.meals["rice_600"]
    response = client.post(
        _meal_url(sp, meal, "servings"),
        {"revision": "1", "servings": "lots", "as": "dialog"},
        HTTP_HX_REQUEST="true",
    )
    page = _text(response)
    assert response.status_code == 200 and page.strip().startswith('<form id="plan-edit-form"')
    assert "Enter servings as a number" in page and 'value="lots"' in page
    assert _revision(sp) == 1


def test_a_stale_form_says_redo_and_keeps_the_values(client, sp):
    meal = sp.meals["rice_600"]
    apply_edit(sp.plan, ChangeServings(meal, 5), 1, Actor(sp.household.owner, ChangeSource.MANUAL))
    response = client.post(
        _meal_url(sp, meal, "servings"),
        {"revision": "1", "servings": "2"},
        HTTP_HX_REQUEST="true",
    )
    page = _text(response)
    assert STALE in page and 'value="2"' in page
    meal.refresh_from_db()
    assert meal.servings_override == 5
    # The kept form now carries the current revision, so Save again redoes it on purpose.
    assert 'name="revision" value="2"' in page
    client.post(_meal_url(sp, meal, "servings"), {"revision": "2", "servings": "2"})
    meal.refresh_from_db()
    assert meal.servings_override == 2


def test_a_saved_edit_redirects_htmx_to_the_page(client, sp):
    response = client.post(
        _meal_url(sp, sp.meals["rice_600"], "servings"),
        {"revision": "1", "servings": "2"},
        HTTP_HX_REQUEST="true",
    )
    assert response.status_code == 204 and response["HX-Redirect"] == _dated(sp)


def test_eaters_edit(client, sp):
    meal = sp.meals["rice_600"]
    jo = sp.members["jo"]
    client.post(_meal_url(sp, meal, "eaters"), {"revision": "1", "eaters": [jo.pk]})
    assert list(meal.eaters.all()) == [jo]
    page = _text(client.post(_meal_url(sp, meal, "eaters"), {"revision": "2"}))
    assert "Pick at least one person." in page
    assert list(meal.eaters.all()) == [jo]


def test_eaters_from_another_household_are_refused(client, sp):
    user = get_user_model().objects.create_user(username="other")
    other = Household.objects.create(owner=user, name="Other")
    sam = HouseholdMember.objects.create(household=other, name="Sam", is_owner=True)
    meal = sp.meals["rice_600"]
    page = _text(client.post(_meal_url(sp, meal, "eaters"), {"revision": "1", "eaters": [sam.pk]}))
    assert "Select a valid choice" in page and _revision(sp) == 1


def test_change_recipe_from_the_picker(client, sp):
    meal = sp.meals["rice_600"]
    url = _meal_url(sp, meal, "recipe")
    page = _text(client.get(url))
    assert "Choose a recipe" in page and "Red lentil soup" in page
    results = _text(
        client.get(url, {"q": "lentil"}, HTTP_HX_REQUEST="true", HTTP_HX_TARGET="picker-results")
    )
    assert results.startswith('<div id="picker-results"')
    assert "Red lentil soup" in results and "Turkey chili" not in results
    soup = sp.versions["red-lentil-soup"]
    client.post(url, {"revision": "1", "recipe": soup.pk})
    meal.refresh_from_db()
    assert meal.recipe_version == soup


def test_move_to_an_empty_slot(client, sp):
    meal = sp.meals["rice_600"]
    url = _meal_url(sp, meal, "move")
    page = _text(client.get(url))
    assert "Move Chicken and vegetable rice bowl" in page
    assert "Sample week runs Sun, Dec 13 to Sat, Dec 19." in page
    client.post(url, {"revision": "1", "cell": "2026-12-13|lunch"})
    meal.refresh_from_db()
    assert (meal.date, meal.slot) == (sp.sunday, "lunch")


def test_move_onto_a_meal_keeps_both_or_replaces(client, sp):
    meal = sp.meals["rice_600"]
    taken = sp.meals["rice_400"]  # Monday lunch
    url = _meal_url(sp, meal, "move")
    assert 'data-clash="Sesame tofu rice bowl"' in _text(client.get(url))
    client.post(url, {"revision": "1", "cell": "2026-12-14|lunch", "on_clash": "keep"})
    assert Meal.objects.filter(pk=taken.pk).exists()
    assert sp.plan.meals.filter(date=taken.date, slot="lunch").count() == 2

    other = sp.meals["freezes"]  # Friday dinner
    url = _meal_url(sp, other, "move")
    client.post(
        url, {"revision": str(_revision(sp)), "cell": "2026-12-14|lunch", "on_clash": "replace"}
    )
    assert list(sp.plan.meals.filter(date=taken.date, slot="lunch")) == [other]
    # Replace deletes both meals there, then moves, in one transaction.
    assert sp.plan.changes.count() == 4


def test_toast_undo_after_replace_brings_both_meals_back(client, sp):
    moved = sp.meals["freezes"]  # Friday dinner
    taken = sp.meals["rice_400"]  # Monday lunch
    before = (moved.date, moved.slot)
    response = client.post(
        _meal_url(sp, moved, "move"),
        {"revision": "1", "cell": "2026-12-14|lunch", "on_clash": "replace"},
        follow=True,
    )
    assert not Meal.objects.filter(pk=taken.pk).exists()
    toast = response.context["toasts"][0]
    first = sp.plan.changes.order_by("pk").first()
    assert toast.action == "Undo" and toast.url == _dated(sp, "undo_to", first.pk)

    client.post(toast.url, {"revision": toast.revision})
    taken.refresh_from_db()
    moved.refresh_from_db()
    assert (taken.date, taken.slot) == (sp.sunday + datetime.timedelta(days=1), "lunch")
    assert (moved.date, moved.slot) == before
    assert not sp.plan.changes.exists()


def test_move_sheet_picks_a_day_then_a_slot(client, sp):
    meal = sp.meals["rice_600"]  # Sunday dinner
    url = _meal_url(sp, meal, "move")
    sheet = _text(client.get(url, {"as": "sheet"}, HTTP_HX_REQUEST="true"))
    assert "From Sun, Dec 13 dinner. Sample week runs Dec 13" in sheet
    assert 'value="2026-12-13" data-move-day checked' in sheet
    assert 'data-move-panel="2026-12-14" role="radiogroup" aria-label="Mon, Dec 14" hidden' in sheet
    assert "Replaces Sesame tofu rice bowl?" in sheet
    assert "move-grid" not in sheet
    # The day chips are only for showing a day; the slot alone moves the meal.
    client.post(url, {"revision": "1", "move_day": "2026-12-14", "cell": "2026-12-14|breakfast"})
    meal.refresh_from_db()
    assert (meal.date, meal.slot) == (sp.sunday + datetime.timedelta(days=1), "breakfast")


def test_move_outside_the_plan_is_refused(client, sp):
    meal = sp.meals["rice_600"]
    page = _text(
        client.post(_meal_url(sp, meal, "move"), {"revision": "1", "cell": "2026-12-25|lunch"})
    )
    assert "Tap a slot inside the plan." in page and _revision(sp) == 1


def test_delete_shows_undo_and_undo_brings_it_back(client, sp):
    meal = sp.meals["rice_600"]
    response = client.post(_meal_url(sp, meal, "delete"), {"revision": "1"}, follow=True)
    assert not Meal.objects.filter(pk=meal.pk).exists()
    toast = response.context["toasts"][0]
    assert toast.text == "Deleted Chicken and vegetable rice bowl" and toast.action == "Undo"
    assert toast.url == _dated(sp, "undo") and toast.revision == 2
    client.post(toast.url, {"revision": toast.revision})
    assert Meal.objects.filter(pk=meal.pk).exists()


def test_delete_needs_a_post(client, sp):
    assert client.get(_meal_url(sp, sp.meals["rice_600"], "delete")).status_code == 405


def test_add_a_cook_day_from_a_warning(client, sp):
    url = _dated(sp, "cook_day")
    page = _text(client.get(url, {"day": "2026-12-15"}))
    assert "Suggested" in page and 'value="2026-12-15" checked' in page
    assert "Tue, Dec 15 · Dinner" in page and "Roasted vegetable pasta" in page
    client.post(url, {"revision": "1", "day": "2026-12-15"})
    sp.plan.refresh_from_db()
    assert datetime.date(2026, 12, 15) in sp.plan.cook_dates
    page = _text(client.get(url))
    assert 'value="2026-12-15" disabled' in page
    page = _text(client.post(url, {"revision": "2", "day": "2026-12-15"}))
    assert "Pick a day that isn&#x27;t a cook day." in page


# ---------- Undo and History ----------


def test_undo_to_here_steps_back_past_newer_changes(client, sp):
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    meal = sp.meals["rice_600"]
    first = apply_edit(sp.plan, ChangeServings(meal, 4), 1, me)
    apply_edit(sp.plan, ChangeServings(meal, 5), 2, me)
    apply_edit(sp.plan, ChangeServings(meal, 6), 3, me)
    page = _text(client.get(_dated(sp)))
    assert "3 changes since it was placed" in page and "Undo to here" in page
    client.post(_dated(sp, "undo_to", first.pk), {"revision": "4"})
    meal.refresh_from_db()
    assert meal.servings_override is None and not sp.plan.changes.exists()


def test_undo_to_here_with_a_stale_page(client, sp):
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    change = apply_edit(sp.plan, ChangeServings(sp.meals["rice_600"], 4), 1, me)
    response = client.post(_dated(sp, "undo_to", change.pk), {"revision": "1"}, follow=True)
    assert "Plan changed, reload." in _toasts(response)
    assert sp.plan.changes.count() == 1


def test_history_names_callie_and_connected_agents(client, sp):
    owner = sp.household.owner
    sp.plan.changes.create(
        actor=owner, source=ChangeSource.CALLIE, summary="Swapped dinner", before={}
    )
    sp.plan.changes.create(
        actor=owner,
        source=ChangeSource.CONNECTED_AGENT,
        agent="Claude",
        summary="Moved lunch",
        before={},
    )
    page = _text(client.get(_dated(sp)))
    assert "Callie: swapped dinner" in page and "Claude (connected agent): moved lunch" in page


# ---------- Remove and Save to library ----------


def test_remove_takes_the_plan_off_and_locks_its_page(client, sp):
    response = client.post(_dated(sp, "remove"), follow=True)
    assert response.redirect_chain[-1][0] == reverse("planning:planner") + "?date=2026-12-13"
    sp.plan.refresh_from_db()
    assert sp.plan.state == PlanState.REMOVED
    page = _text(client.get(_dated(sp)))
    assert "Removed from the calendar" in page
    assert _meal_url(sp, sp.meals["rice_600"], "servings") not in page
    response = client.post(
        _meal_url(sp, sp.meals["rice_600"], "servings"),
        {"revision": str(_revision(sp)), "servings": "2"},
    )
    assert "This plan was removed." in _text(response)


def test_save_to_library_copies_the_plan(client, sp):
    response = client.post(_dated(sp, "save"), follow=True)
    copy = PlanTemplate.objects.exclude(pk=sp.template.pk).get(household=sp.household)
    assert copy.name == "Sample week" and copy.meals.count() == 13
    toast = response.context["toasts"][0]
    assert toast.action == "Open" and toast.url == reverse("planning:plan", args=[copy.pk])
    assert _revision(sp) == 1


# ---------- Saved plans and the Planner ----------


def test_saved_plan_edits_and_undo(client, sp):
    meal = sp.template.meals.get(day=0, slot="dinner")
    url = reverse("planning:plan_meal", args=[sp.template.pk, meal.pk, "servings"])
    client.post(url, {"revision": "1", "servings": "2"})
    meal.refresh_from_db()
    assert meal.servings_override == 2
    page = _text(client.get(reverse("planning:plan", args=[sp.template.pk])))
    assert "Set Day 1 dinner to 2 servings" in page
    client.post(reverse("planning:plan_undo", args=[sp.template.pk]), {"revision": "2"})
    meal.refresh_from_db()
    assert meal.servings_override is None


def test_saved_plan_move_grid_uses_plan_days(client, sp):
    meal = sp.template.meals.get(day=0, slot="dinner")
    url = reverse("planning:plan_meal", args=[sp.template.pk, meal.pk, "move"])
    page = _text(client.get(url))
    assert "Tap a slot in Sample week." in page and "Saved plan · 7 days" in page
    client.post(url, {"revision": "1", "cell": "6|breakfast"})
    meal.refresh_from_db()
    assert (meal.day, meal.slot) == (6, "breakfast")


def test_planner_meal_menu_edits_and_comes_back(client, sp):
    planner = reverse("planning:planner") + "?date=2026-12-13"
    page = _text(client.get(planner))
    meal = sp.meals["rice_600"]
    assert _meal_url(sp, meal, "servings") + "?revision=1&amp;next=" in page
    response = client.post(
        _meal_url(sp, meal, "delete"), {"revision": "1", "next": planner}, follow=True
    )
    assert response.redirect_chain[-1][0] == planner
    toast = response.context["toasts"][0]
    assert toast.action == "Undo" and toast.revision == 2
    assert 'name="next" value="/planner/?date=2026-12-13"' in _text(response)


def test_next_must_stay_on_this_site(client, sp):
    response = client.post(
        _meal_url(sp, sp.meals["rice_600"], "servings"),
        {"revision": "1", "servings": "2", "next": "https://example.com/"},
    )
    assert response.url == _dated(sp)
