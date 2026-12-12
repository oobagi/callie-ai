"""Saved plans list and the saved plan page (#59)."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from accounts.models import Household, HouseholdMember
from planning.models import ChangeSource, PlanTemplate, TemplateMeal
from planning.services.edits import Actor, ChangeServings, apply_edit
from rotation.models import Rotation, RotationEntry
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db

LIST = reverse("planning:saved_plans")


@pytest.fixture
def sp(client):
    sp = sample_plan()
    client.force_login(sp.household.owner)
    return sp


def _plan(sp, name, **flags):
    template = PlanTemplate.objects.create(household=sp.household, name=name, days=1, **flags)
    TemplateMeal.objects.create(
        template=template, recipe_version=sp.versions["red-lentil-soup"], day=0, slot="lunch"
    )
    return template


def _url(name, template):
    return reverse(f"planning:{name}", args=[template.pk])


def _toast_texts(response):
    return [str(m) for m in response.context["messages"]] if response.context else []


# ---------- List ----------


def test_list_needs_sign_in(client):
    response = client.get(LIST)
    assert response.status_code == 302 and "/login/" in response.url


def test_list_shows_cards_and_hides_one_meal_plans(client, sp):
    _plan(sp, "", is_hidden=True)
    _plan(sp, "Soup draft", is_draft=True)
    page = client.get(LIST).content.decode()
    assert "Sample week" in page and "7 days · 13 meals" in page
    assert "Soup draft" in page and "plan-badge--draft" in page
    assert page.count('<article class="plan-card') == 2


def test_list_filters_and_search(client, sp):
    _plan(sp, "Soup draft", is_draft=True)
    drafts = client.get(LIST, {"view": "drafts"}).content.decode()
    assert "Soup draft" in drafts and "Sample week" not in drafts
    found = client.get(LIST, {"q": "sample"}).content.decode()
    assert "Sample week" in found and "Soup draft" not in found


def test_htmx_search_returns_only_the_results(client, sp):
    response = client.get(
        LIST, {"q": "sample"}, HTTP_HX_REQUEST="true", HTTP_HX_TARGET="plan-results"
    )
    page = response.content.decode()
    assert page.startswith('<section id="plan-results"') and "Sample week" in page


def test_no_results_escapes_the_query(client, sp):
    page = client.get(LIST, {"q": "<b>fish</b>"}).content.decode()
    assert "No plans match" in page and "&lt;b&gt;fish&lt;/b&gt;" in page
    assert "<b>fish</b>" not in page
    assert "Clear search" in page


@pytest.mark.parametrize(
    ("view", "title"),
    [
        ("favorites", "No favorite plans"),
        ("drafts", "No drafts"),
        ("archived", "No archived plans"),
    ],
)
def test_empty_filters_say_so(client, sp, view, title):
    sp.template.is_favorite = False
    sp.template.save(update_fields=["is_favorite"])
    page = client.get(LIST, {"view": view}).content.decode()
    assert title in page and "Show all plans" in page


def test_empty_library_offers_generate_and_recipes(client):
    user = get_user_model().objects.create_user(username="new", email="new@example.com")
    Household.objects.create(owner=user, name="New")
    client.force_login(user)
    page = client.get(LIST).content.decode()
    assert "No saved plans yet" in page
    assert 'class="state state--page"' in page
    assert reverse("planning:plan_new") in page and reverse("catalog:recipes") in page
    assert "Search plans" not in page


def test_restriction_badge(client, sp):
    max_ = sp.members["max"]
    max_.diet = [{"name": "Vegetarian", "firm": True, "custom": False}]
    max_.save(update_fields=["diet"])
    assert "Check diet" in client.get(LIST).content.decode()


# ---------- Plan page ----------


def test_plan_page_shows_meals_prep_and_groceries(client, sp):
    page = client.get(_url("plan", sp.template)).content.decode()
    for text in ("Day 1", "Day 7", "Meals", "Prep", "Groceries", "At a glance", "For 3 people"):
        assert text in page
    assert sp.versions["chicken-rice-bowl"].title in page
    # Groceries are an estimate with no checkboxes.
    groceries = page.split('id="plan-groceries"')[1].split("</section>")[0]
    assert "White rice" in groceries or "white rice" in groceries.lower()
    assert 'type="checkbox"' not in groceries
    assert reverse("planning:plan_place", args=[sp.template.pk]) in page


def test_plan_page_marks_drafts(client, sp):
    draft = _plan(sp, "Soup draft", is_draft=True)
    page = client.get(_url("plan", draft)).content.decode()
    assert "plan-badge--draft" in page
    assert reverse("planning:plan_place", args=[draft.pk]) not in page


def test_plan_page_is_scoped_to_the_household(client, sp):
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    household = Household.objects.create(owner=user, name="Other")
    HouseholdMember.objects.create(household=household, name="Sam", is_owner=True)
    client.force_login(user)
    assert client.get(_url("plan", sp.template)).status_code == 404
    for action in ("plan_favorite", "plan_duplicate", "plan_archive", "plan_rename", "plan_undo"):
        assert client.post(_url(action, sp.template)).status_code == 404
    sp.template.refresh_from_db()
    assert sp.template.is_favorite and not sp.template.is_archived


def test_hidden_plans_have_no_page(client, sp):
    hidden = _plan(sp, "", is_hidden=True)
    assert client.get(_url("plan", hidden)).status_code == 404


# ---------- Actions ----------


def test_favorite_from_the_list_with_htmx(client, sp):
    response = client.post(
        _url("plan_favorite", sp.template),
        {"favorite": "0", "next": "list"},
        HTTP_HX_REQUEST="true",
    )
    assert 'aria-pressed="false"' in response.content.decode()
    sp.template.refresh_from_db()
    assert not sp.template.is_favorite


def test_favorite_without_script_goes_back(client, sp):
    response = client.post(_url("plan_favorite", sp.template), {"favorite": "0", "next": "list"})
    assert response.url == LIST


def test_duplicate_offers_to_open_the_copy(client, sp):
    response = client.post(_url("plan_duplicate", sp.template), follow=True)
    copy = PlanTemplate.objects.get(name="Sample week copy")
    page = response.content.decode()
    assert "Copy made" in page and _url("plan", copy) in page


def test_archive_shows_undo_and_unarchive_brings_it_back(client, sp):
    response = client.post(_url("plan_archive", sp.template), follow=True)
    assert response.redirect_chain[-1][0] == LIST
    page = response.content.decode()
    assert "Archived Sample week" in page and _url("plan_unarchive", sp.template) in page
    sp.template.refresh_from_db()
    assert sp.template.is_archived
    client.post(_url("plan_unarchive", sp.template))
    sp.template.refresh_from_db()
    assert not sp.template.is_archived


def test_archive_in_rotation_asks_first(client, sp):
    rotation = Rotation.objects.create(household=sp.household)
    RotationEntry.objects.create(rotation=rotation, position=0, template=sp.template)
    page = client.get(_url("plan", sp.template)).content.decode()
    assert "It also comes off your rotation" in page
    response = client.post(_url("plan_archive", sp.template))
    assert response.url.endswith("?confirm=archive")
    sp.template.refresh_from_db()
    assert not sp.template.is_archived
    response = client.post(
        _url("plan_archive", sp.template), {"remove_from_rotation": "1"}, follow=True
    )
    sp.template.refresh_from_db()
    assert sp.template.is_archived and not RotationEntry.objects.exists()
    # Unarchive can't put the rotation row back, so there's no Undo.
    page = response.content.decode()
    assert "Archived Sample week" in page and _url("plan_unarchive", sp.template) not in page


def test_unarchive_from_the_plan_page_stays_there(client, sp):
    client.post(_url("plan_archive", sp.template))
    response = client.post(_url("plan_unarchive", sp.template), {"next": "plan"})
    assert response.url == _url("plan", sp.template)
    response = client.post(_url("plan_unarchive", sp.template), {"next": "https://example.com/"})
    assert response.url == LIST


def test_rename(client, sp):
    client.post(_url("plan_rename", sp.template), {"name": "  Weeknight bowls "})
    sp.template.refresh_from_db()
    assert sp.template.name == "Weeknight bowls"
    response = client.post(_url("plan_rename", sp.template), {"name": " "}, follow=True)
    assert "Name the plan." in response.content.decode()


def test_undo_reverts_the_last_change(client, sp):
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    meal = sp.template.meals.first()
    apply_edit(sp.template, ChangeServings(meal, 5), sp.template.revision, me)
    sp.template.refresh_from_db()
    page = client.get(_url("plan", sp.template)).content.decode()
    assert "History" in page and "You:" in page
    client.post(_url("plan_undo", sp.template), {"revision": sp.template.revision})
    meal.refresh_from_db()
    assert meal.servings_override is None


def test_stale_undo_says_reload(client, sp):
    me = Actor(sp.household.owner, ChangeSource.MANUAL)
    apply_edit(sp.template, ChangeServings(sp.template.meals.first(), 5), 1, me)
    response = client.post(_url("plan_undo", sp.template), {"revision": "1"}, follow=True)
    assert "Plan changed, reload." in response.content.decode()


def test_all_archived_points_to_archived(client, sp):
    sp.template.is_archived = True
    sp.template.save(update_fields=["is_archived"])
    page = client.get(LIST).content.decode()
    assert "All your plans are archived." in page and f"{LIST}?view=archived" in page


def test_history_names_people_not_usernames(client, sp):
    owner = sp.household.owner
    other = get_user_model().objects.create_user(username="x7f3k", first_name="Riley")
    sp.template.changes.create(
        actor=owner, source=ChangeSource.MANUAL, summary="Moved lunch", before={}
    )
    sp.template.changes.create(
        actor=other, source=ChangeSource.MANUAL, summary="Moved dinner", before={}
    )
    page = client.get(_url("plan", sp.template)).content.decode()
    assert "You: moved lunch" in page and "Riley: moved dinner" in page and "x7f3k" not in page


def test_tabs_need_no_script(client, sp):
    page = client.get(_url("plan", sp.template)).content.decode()
    # Every panel is in the page; CSS shows the one whose tab is checked.
    assert page.count("data-plan-panel=") == 3 and 'value="meals" checked' in page
    assert 'plan-panel" hidden' not in page
