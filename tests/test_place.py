"""Calendar placement pages (#60) and the Planner's clash and warning popups, on the sample plan
(Sun Dec 13 to Sat Dec 19, 2026). "Today" is Thu Dec 10 unless a test says otherwise."""

import datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from accounts.models import Household, HouseholdMember
from planning.models import ChangeSource, Meal, MealPlan, PlanChange, PlanState
from planning.services.edits import Actor, undo
from planning.services.placement import apply_placement, preview_placement
from planning.services.prep import rebuild_prep
from planning.services.shopping import rebuild_shopping
from tests.helpers import SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)
TODAY = SAMPLE_SUNDAY - 3 * DAY  # Thu Dec 10
NEXT_SUNDAY = SAMPLE_SUNDAY + 7 * DAY
LA = ZoneInfo("America/Los_Angeles")


@pytest.fixture
def sp():
    sp = sample_plan()
    rebuild_prep(sp.plan)
    rebuild_shopping(sp.plan)
    return sp


@pytest.fixture
def owner(sp, client):
    client.force_login(sp.household.owner)
    return client


@pytest.fixture(autouse=True)
def today():
    moment = datetime.datetime.combine(TODAY, datetime.time(9), tzinfo=LA)
    with mock.patch("django.utils.timezone.now", return_value=moment):
        yield


@pytest.fixture
def stranger(client):
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=user, name="Other")
    HouseholdMember.objects.create(household=household, name="Sam", is_owner=True)
    other = Client()
    other.force_login(user)
    return other


def plan_url(sp, **params):
    url = reverse("planning:plan_place", args=[sp.template.pk])
    return url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")


def quesadillas(sp):
    return sp.versions["black-bean-quesadillas"]


def preview_form(client, url, **params):
    """GET the panel, then the fields its form would post."""
    response = client.get(url, params)
    assert response.status_code == 200
    ctx = response.context
    data = {
        "placement_key": str(ctx["placement_key"]),
        "revision": ctx["revision"],
        "seen": ctx["seen"],
        "next": "/planner/",
    }
    picked = ctx["picked"]
    if picked.template:
        data["start"] = picked.start.isoformat()
    else:
        data.update(recipe=picked.recipe.pk, date=picked.start.isoformat(), slot=picked.slot)
    for row in ctx["clash_rows"]:
        data[f"choice-{row.key}"] = row.choice
    return response, data


# ---------- The panel ----------


def test_plan_place_shows_the_week_with_new_meals_on_top(sp, owner):
    response = owner.get(plan_url(sp, start=NEXT_SUNDAY.isoformat()))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Place Sample week" in html
    assert "Pick the first day" in html
    ctx = response.context
    assert ctx["preview"].start == NEXT_SUNDAY
    assert ctx["clash_rows"] == []
    assert ctx["range_label"] == "Sun, Dec 20 to Sat, Dec 26"
    # The week grid starts on the Monday of the start day's week, with the new meals green.
    assert ctx["picked"].week == NEXT_SUNDAY - 6 * DAY
    new_cells = [cell for _, row in ctx["rows"] for cell in row if cell.new]
    assert new_cells and all(cell.date == NEXT_SUNDAY for cell in new_cells)
    assert 'class="place-cell place-cell--new' in html


def test_the_panel_alone_for_the_dialog(sp, owner):
    response = owner.get(plan_url(sp), headers={"HX-Request": "true"})
    html = response.content.decode()
    assert response.status_code == 200
    assert "<html" not in html and 'id="place-panel"' in html
    # The default start is next Monday; the dialog's Cancel closes it.
    assert response.context["picked"].start == datetime.date(2026, 12, 14)
    assert 'data-bs-dismiss="modal"' in html


def test_existing_meals_show_in_the_grid_and_clashes_are_listed(sp, owner):
    response = owner.get(plan_url(sp, start=SAMPLE_SUNDAY.isoformat()))
    ctx = response.context
    assert len(ctx["clash_rows"]) == len(ctx["preview"].clashes) > 0
    assert ctx["clash_plans"] == sp.plan.name
    # Every clash defaults to Keep both, so nothing is replaced without asking.
    assert {row.choice for row in ctx["clash_rows"]} == {"keep_both"}
    html = response.content.decode()
    assert "Keep existing" in html and "Replace" in html and "Keep both" in html
    assert 'place-cell__badge">Clash' in html


def test_past_days_have_no_link(sp, owner):
    response = owner.get(plan_url(sp, week=(TODAY - 3 * DAY).isoformat()))
    columns = response.context["columns"]
    assert [column.past for column in columns] == [True, True, True, False, False, False, False]
    assert all(not column.url for column in columns if column.past)
    assert all(not cell.url for _, row in response.context["rows"] for cell in row if cell.past)


def test_a_past_start_in_the_link_falls_back(sp, owner):
    response = owner.get(plan_url(sp, start=(TODAY - DAY).isoformat()))
    assert response.context["picked"].start >= TODAY


def test_recipe_needs_a_slot_before_place(sp, owner):
    version = quesadillas(sp)
    url = reverse("planning:place")
    response = owner.get(url, {"recipe": version.recipe.pk, "date": NEXT_SUNDAY.isoformat()})
    assert response.status_code == 200
    assert response.context["preview"] is None
    assert "Tap a slot to put it there." in response.content.decode()
    response = owner.get(
        url, {"recipe": version.recipe.pk, "date": NEXT_SUNDAY.isoformat(), "slot": "lunch"}
    )
    assert response.context["preview"].meals[0].slot == "lunch"
    assert "Makes" in response.context["servings"]


def test_chooser_lists_saved_plans_and_recipes(sp, owner):
    response = owner.get(reverse("planning:place"), {"date": NEXT_SUNDAY.isoformat()})
    ctx = response.context
    assert ctx["choosing"]
    assert [template.pk for template, _ in ctx["templates"]] == [sp.template.pk]
    assert all("date=2026-12-20" in url for _, url in ctx["templates"])
    assert all(card.recipe.kind != "component" for card, _ in ctx["cards"])
    response = owner.get(reverse("planning:place"), {"q": "quesadilla", "tab": "recipe"})
    assert [card.version for card, _ in response.context["cards"]] == [quesadillas(sp)]


def test_place_needs_login(client, sp):
    response = client.get(plan_url(sp))
    assert response.status_code == 302 and "/login" in response["Location"]


def test_another_households_plan_or_recipe_is_404(sp, owner, stranger):
    assert stranger.get(plan_url(sp)).status_code == 404
    assert stranger.post(plan_url(sp), {"start": NEXT_SUNDAY.isoformat()}).status_code == 404
    mine = MealPlan.objects.get(pk=sp.plan.pk).source_template
    assert stranger.get(reverse("planning:place"), {"plan": mine.pk}).status_code == 404


# ---------- Placing ----------


def test_place_a_plan_and_land_back_with_a_toast(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    before = MealPlan.objects.count()
    response = owner.post(plan_url(sp), data, follow=True)
    assert MealPlan.objects.count() == before + 1
    plan = MealPlan.objects.latest("pk")
    assert (plan.start_date, plan.source_template_id) == (NEXT_SUNDAY, sp.template.pk)
    assert response.redirect_chain[-1][0] == "/planner/"
    html = response.content.decode()
    assert "Placed on Dec 20–26" in html
    assert reverse("planning:dated_plan", args=[plan.pk]) in html
    assert reverse("planning:unplace", args=[plan.pk]) in html


def test_place_from_the_dialog_redirects_with_htmx(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    data["next"] = reverse("planning:plan", args=[sp.template.pk])
    response = owner.post(plan_url(sp), data, headers={"HX-Request": "true"})
    assert response.status_code == 204
    assert response["HX-Redirect"] == data["next"]


def test_next_must_stay_on_this_site(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    data["next"] = "https://evil.example/"
    response = owner.post(plan_url(sp), data)
    assert response["Location"].startswith("/planner/?date=2026-12-20")


def test_double_submit_places_once(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    before = MealPlan.objects.count()
    first = owner.post(plan_url(sp), data)
    second = owner.post(plan_url(sp), data)
    assert first.status_code == second.status_code == 302
    assert MealPlan.objects.count() == before + 1


def test_placing_one_plan_twice_gives_each_its_own_shopping_lines(sp, owner):
    for start in (NEXT_SUNDAY, NEXT_SUNDAY + 7 * DAY):
        _, data = preview_form(owner, plan_url(sp), start=start.isoformat())
        assert owner.post(plan_url(sp), data).status_code == 302
    first, second = MealPlan.objects.filter(source_template=sp.template).exclude(pk=sp.plan.pk)
    assert first.shopping_items.exists() and second.shopping_items.exists()
    assert not set(first.shopping_items.values_list("pk", flat=True)) & set(
        second.shopping_items.values_list("pk", flat=True)
    )
    assert first.shopping_items.count() == second.shopping_items.count()


def test_a_past_start_is_refused(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    data["start"] = (TODAY - DAY).isoformat()
    before = MealPlan.objects.count()
    response = owner.post(plan_url(sp), data)
    assert response.status_code == 422
    assert "Pick today or a later day." in response.content.decode()
    assert MealPlan.objects.count() == before


def test_today_is_allowed(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=TODAY.isoformat())
    assert owner.post(plan_url(sp), data).status_code == 302


def test_csrf_is_required(sp):
    client = Client(enforce_csrf_checks=True)
    client.force_login(sp.household.owner)
    response = client.post(plan_url(sp), {"start": NEXT_SUNDAY.isoformat()})
    assert response.status_code == 403
    response = client.post(reverse("planning:unplace", args=[sp.plan.pk]))
    assert response.status_code == 403


def test_keep_both_places_beside_the_old_meals(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=SAMPLE_SUNDAY.isoformat())
    old = sp.plan.meals.count()
    assert owner.post(plan_url(sp), data).status_code == 302
    assert MealPlan.objects.get(pk=sp.plan.pk).meals.count() == old
    new = MealPlan.objects.latest("pk")
    assert new.meals.count() == old


def test_replace_is_undoable_from_the_other_plans_history(sp, owner):
    response, data = preview_form(owner, plan_url(sp), start=SAMPLE_SUNDAY.isoformat())
    row = response.context["clash_rows"][0]
    data[f"choice-{row.key}"] = "replace"
    for other in response.context["clash_rows"][1:]:
        data[f"choice-{other.key}"] = "keep_existing"
    old_meals = sp.plan.meals.count()

    response = owner.post(plan_url(sp), data, follow=True)
    html = response.content.decode()
    placed = MealPlan.objects.latest("pk")
    # After a Replace the toast offers View only; Undo lives in the other plan's History.
    assert reverse("planning:dated_plan", args=[placed.pk]) in html
    assert reverse("planning:unplace", args=[placed.pk]) not in html

    plan = MealPlan.objects.get(pk=sp.plan.pk)
    assert plan.meals.count() < old_meals
    change = plan.changes.latest("pk")
    assert change.source == ChangeSource.CALENDAR_CLASH
    assert change.summary.startswith("Replaced ")
    undo(plan, plan.revision, Actor(sp.household.owner, ChangeSource.MANUAL))
    assert MealPlan.objects.get(pk=sp.plan.pk).meals.count() == old_meals


def test_a_missing_clash_choice_is_refused(sp, owner):
    response, data = preview_form(owner, plan_url(sp), start=SAMPLE_SUNDAY.isoformat())
    data.pop(f"choice-{response.context['clash_rows'][0].key}")
    before = MealPlan.objects.count()
    response = owner.post(plan_url(sp), data)
    assert response.status_code == 422
    assert "Choose what to do with each clash." in response.content.decode()
    assert MealPlan.objects.count() == before


def test_the_calendar_moving_since_the_preview_is_refused(sp, owner):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    # Someone places a recipe in that week meanwhile.
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    apply_placement(preview_placement(sp.household, quesadillas(sp), NEXT_SUNDAY, "dinner"), {}, me)
    before = MealPlan.objects.count()
    response = owner.post(plan_url(sp), data, headers={"HX-Request": "true"})
    assert response.status_code == 200  # htmx swaps only 2xx
    assert "The calendar changed" in response.content.decode()
    assert MealPlan.objects.count() == before
    # The re-shown panel lists the new clash.
    assert response.context["clash_rows"]


def test_place_a_recipe_in_a_slot(sp, owner):
    version = quesadillas(sp)
    url = reverse("planning:place")
    _, data = preview_form(
        owner, url, recipe=version.recipe.pk, date=NEXT_SUNDAY.isoformat(), slot="lunch"
    )
    response = owner.post(url, data)
    assert response.status_code == 302
    plan = MealPlan.objects.latest("pk")
    meal = plan.meals.get()
    assert (meal.date, meal.slot, meal.recipe_version) == (NEXT_SUNDAY, "lunch", version)
    assert plan.source_template.is_hidden


def test_a_recipe_in_a_taken_slot_asks(sp, owner):
    version = quesadillas(sp)
    url = reverse("planning:place")
    response, data = preview_form(
        owner, url, recipe=version.recipe.pk, date=SAMPLE_SUNDAY.isoformat(), slot="dinner"
    )
    (row,) = response.context["clash_rows"]
    html = response.content.decode()
    assert f"Clashes with {row.existing}" in html
    data[f"choice-{row.key}"] = "replace"
    assert owner.post(url, data).status_code == 302
    assert not sp.plan.meals.filter(date=SAMPLE_SUNDAY, slot="dinner").exists()


def test_another_households_recipe_is_404(sp, stranger):
    response = stranger.get(reverse("planning:place"), {"recipe": 999999})
    assert response.status_code == 404


def test_undo_from_the_toast_removes_the_placement(sp, owner, stranger):
    _, data = preview_form(owner, plan_url(sp), start=NEXT_SUNDAY.isoformat())
    owner.post(plan_url(sp), data)
    plan = MealPlan.objects.latest("pk")
    assert stranger.post(reverse("planning:unplace", args=[plan.pk])).status_code == 404
    response = owner.post(reverse("planning:unplace", args=[plan.pk]), {"next": "/planner/"})
    assert response["Location"] == "/planner/"
    plan.refresh_from_db()
    assert plan.state == PlanState.REMOVED
    assert not plan.shopping_items.exists()


# ---------- Entry points ----------


def test_place_is_reachable_from_calendar_plan_page_and_recipe_page(sp, owner):
    hx = 'hx-target="#place-dialog-body"'
    planner = owner.get(reverse("planning:calendar")).content.decode()
    assert hx in planner and 'id="place-dialog"' in planner
    plan_page = owner.get(reverse("planning:plan", args=[sp.template.pk])).content.decode()
    assert plan_url(sp) in plan_page and hx in plan_page
    recipe = quesadillas(sp).recipe
    recipe_page = owner.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    assert f"{reverse('planning:place')}?recipe={recipe.pk}" in recipe_page and hx in recipe_page


# ---------- Planner popups ----------


@pytest.fixture
def kept_both(sp, owner):
    """Place a recipe on Sun Dec 13 dinner beside the sample plan's dinner (Keep both)."""
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    preview = preview_placement(sp.household, quesadillas(sp), SAMPLE_SUNDAY, "dinner")
    (clash,) = preview.clashes
    plan = apply_placement(preview, {clash.key: "keep_both"}, me)
    old = sp.plan.meals.get(date=SAMPLE_SUNDAY, slot="dinner")
    return old, plan.meals.get()


def test_the_planner_shows_a_clash_popup_for_a_shared_slot(sp, owner, kept_both):
    old, new = kept_both
    with mock.patch(
        "django.utils.timezone.now",
        return_value=datetime.datetime.combine(SAMPLE_SUNDAY, datetime.time(9), tzinfo=LA),
    ):
        response = owner.get(reverse("planning:planner"))
    html = response.content.decode()
    assert "Two meals in this slot" in html
    item = next(i for i in response.context["selected_day"].meals if i.meal.pk == new.pk)
    assert item.clash_existing == [old] and item.clash_new == [new]
    assert reverse("planning:meal_clash", args=[new.pk]) in html


@pytest.mark.parametrize(
    ("choice", "gone"), [("keep_existing", "new"), ("replace", "old"), ("keep_both", None)]
)
def test_resolve_a_clash(sp, owner, kept_both, choice, gone):
    old, new = kept_both
    url = reverse("planning:meal_clash", args=[new.pk])
    response = owner.post(url, {"choice": choice, "seen": [old.pk, new.pk]})
    assert response.status_code == 302
    left = set(Meal.objects.filter(pk__in=[old.pk, new.pk]).values_list("pk", flat=True))
    expected = {old.pk, new.pk} - {{"new": new.pk, "old": old.pk}.get(gone)}
    assert left == expected
    if gone:
        change = PlanChange.objects.latest("pk")
        assert change.source == ChangeSource.CALENDAR_CLASH


def test_resolve_a_clash_that_moved_is_refused(sp, owner, kept_both):
    old, new = kept_both
    url = reverse("planning:meal_clash", args=[new.pk])
    owner.post(url, {"choice": "replace", "seen": [new.pk]})
    assert Meal.objects.filter(pk__in=[old.pk, new.pk]).count() == 2


def test_resolve_a_clash_is_household_scoped(sp, stranger, kept_both):
    _, new = kept_both
    url = reverse("planning:meal_clash", args=[new.pk])
    assert stranger.post(url, {"choice": "replace"}).status_code == 404
    assert stranger.get(url).status_code == 405


def test_add_a_cook_day_from_the_fridge_life_popup(sp, owner):
    meal = sp.meals["cannot_freeze"]
    with mock.patch(
        "django.utils.timezone.now",
        return_value=datetime.datetime.combine(meal.date, datetime.time(9), tzinfo=LA),
    ):
        response = owner.get(reverse("planning:planner"))
    item = next(i for i in response.context["selected_day"].meals if i.meal.pk == meal.pk)
    (warning,) = [w for w in item.warnings if w["kind"] == "fridge_life"]
    assert warning["title"] == "Past its fridge life" and warning["fix_day"]
    assert "Add a cook day" in response.content.decode()

    plan = MealPlan.objects.get(pk=sp.plan.pk)
    url = reverse("planning:meal_cook_day", args=[meal.pk])
    response = owner.post(url, {"day": warning["fix_day"].isoformat(), "revision": plan.revision})
    assert response.status_code == 302
    plan.refresh_from_db()
    assert warning["fix_day"] in plan.cook_dates
    # A stale revision changes nothing.
    response = owner.post(url, {"day": warning["fix_day"].isoformat(), "revision": 1})
    assert MealPlan.objects.get(pk=plan.pk).revision == plan.revision


def test_add_a_cook_day_is_household_scoped(sp, stranger):
    meal = sp.meals["cannot_freeze"]
    url = reverse("planning:meal_cook_day", args=[meal.pk])
    assert stranger.post(url, {"day": meal.date.isoformat(), "revision": 1}).status_code == 404
