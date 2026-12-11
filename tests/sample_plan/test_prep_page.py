"""Prep page (#39) on the sample plan: steps, checks, persistence, thaws, scoping, and CSRF."""

import datetime
import re
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from accounts.models import Household
from catalog.models import Equipment, OwnedEquipment, RecipeVersion
from planning.models import BatchState, CookingBatch, PrepKind, PrepTask
from planning.prep_page import Tip, build_page, duration, highlight
from tests.helpers import SAMPLE_FRIDAY, SAMPLE_SUNDAY, sample_plan

pytestmark = pytest.mark.django_db

TUESDAY = SAMPLE_SUNDAY + datetime.timedelta(days=2)
HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def sp():
    return sample_plan()


@pytest.fixture
def owner_client(client, sp):
    client.force_login(sp.household.owner)
    return client


def page_url(day):
    return f"{reverse('planning:prep')}?date={day.isoformat()}"


def check_url(task):
    return reverse("planning:prep_check", args=[task.pk])


def get(client, day):
    response = client.get(page_url(day))
    assert response.status_code == 200
    return response.content.decode()


def titles(html):
    return re.findall(r'class="prep-step__title"[^>]*>([^<]*)<', html)


def checked_ids(html):
    return set(re.findall(r'id="prep-task-(\d+)"[^>]*?\schecked', html.replace("\n", " ")))


def sunday_tasks(sp):
    """Sunday's steps. Thaws of Sunday's batches show on later days."""
    return PrepTask.objects.filter(
        batch__plan=sp.plan, batch__cook_date=SAMPLE_SUNDAY, kind=PrepKind.STEP
    ).order_by("pk")


# ---------- Showing a day ----------


def test_needs_login(client, sp):
    response = client.get(page_url(SAMPLE_SUNDAY))
    assert response.status_code == 302
    assert reverse("account_login") in response["Location"]


def test_cook_day_lists_steps_once_with_summary(owner_client, sp):
    html = get(owner_client, SAMPLE_SUNDAY)
    names = titles(html)
    # Shared rice is cooked once, with its batch size, before the bowls it feeds.
    assert names.count("Steamed white rice (1 kg)") == 1
    assert names.index("Steamed white rice (1 kg)") < names.index(
        "Chicken and vegetable rice bowl (3 servings)"
    )
    total = sunday_tasks(sp).count()
    assert f"0 of {total} done" in html
    assert "Sun, Dec 13" in html
    assert '<nav class="breadcrumbs"' in html and "Ask Callie about a step..." in html


def test_shared_rice_lists_its_portion_per_meal(owner_client, sp):
    html = get(owner_client, SAMPLE_SUNDAY)
    feeds = re.search(r"Feeds 2 meals</button>(.*?)</li>", html, re.S).group(1)
    assert "Sun dinner, Chicken and vegetable rice bowl" in feeds and "600 g" in feeds
    assert "Mon lunch, Sesame tofu rice bowl" in feeds and "400 g" in feeds


def test_ingredient_words_carry_their_amount(owner_client, sp):
    html = get(owner_client, SAMPLE_SUNDAY)
    # Every tip is a popover in the page's HTML, so opening one never moves the page.
    tips = re.findall(
        r'class="ingredient-word" popovertarget="([^"]+)"[^>]*>([^<]+)</button>'
        r'<span class="ingredient-tip" id="\1" popover',
        html,
    )
    assert tips
    assert 'class="ingredient-tip__amount"' in html


def test_highlight_marks_first_mention_and_plurals():
    tip = Tip("Tomato", "300 g")
    segments = highlight("Dice the tomatoes, then more tomato.", {"tomato": tip})
    assert [s.text for s in segments if s.tip] == ["tomatoes"]
    assert "".join(s.text for s in segments) == "Dice the tomatoes, then more tomato."
    assert highlight("No match here.", {"tomato": tip})[0].tip is None


def test_duration_reads_like_the_summary():
    assert [duration(55), duration(60), duration(110)] == ["55m", "1h", "1h 50m"]


def test_prep_and_plan_pages_list_equipment_the_same_way(owner_client, sp):
    pot = Equipment.objects.create(slug="pot", name="Pot")
    sheet = Equipment.objects.create(slug="sheet-pan", name="Baking sheet")
    # Shared by every batch, so each is listed once. Saved versions are immutable, so the
    # rows go straight into the join table, as in the warnings tests.
    RecipeVersion.equipment.through.objects.bulk_create(
        RecipeVersion.equipment.through(recipeversion=version, equipment=item)
        for version in sp.versions.values()
        for item in (pot, sheet)
    )
    OwnedEquipment.objects.create(household=sp.household, equipment=pot)

    def tiles(items):
        return [(tile.equipment.name, tile.owned) for tile in items]

    expected = [("Baking sheet", False), ("Pot", True)]  # by name, with what the household has
    assert tiles(build_page(sp.household, SAMPLE_SUNDAY).equipment) == expected
    plan = owner_client.get(reverse("planning:plan", args=[sp.template.pk]))
    assert tiles(plan.context["equipment"]) == expected
    for html in [plan.content.decode(), get(owner_client, SAMPLE_SUNDAY)]:
        assert "img/equipment/sheet-pan.png" in html
        assert html.count('class="equipment-legend" aria-hidden="true"') == 1
        assert html.count('class="visually-hidden"> (missing)</span>') == 1

    OwnedEquipment.objects.create(household=sp.household, equipment=sheet)
    assert 'class="equipment-legend"' not in get(owner_client, SAMPLE_SUNDAY)


def test_frozen_meal_gets_a_thaw_step_the_day_before(owner_client, sp):
    html = get(owner_client, TUESDAY)
    assert titles(html) == ["Thaw red lentil soup in the fridge"]
    assert "Overnight" in html and "Feeds 1 meal" in html


def test_cant_freeze_meal_warns_with_add_a_cook_day(owner_client, sp):
    html = get(owner_client, SAMPLE_SUNDAY)
    assert "Tuna pasta salad is eaten 4 days after" in html
    assert "Add a cook day on Mon, Dec 14" in html


def test_day_without_prep_says_so(owner_client, sp):
    html = get(owner_client, SAMPLE_SUNDAY - datetime.timedelta(days=5))
    assert "Nothing to prep" in html and "prep-step" not in html


def test_no_date_opens_the_next_prep_day(owner_client, sp):
    with mock.patch(
        "planning.prep_views.household_today", return_value=SAMPLE_SUNDAY + datetime.timedelta(1)
    ):
        html = owner_client.get(reverse("planning:prep")).content.decode()
    assert "Tue, Dec 15" in html and "Thaw red lentil soup" in html


def test_bad_date_falls_back(owner_client, sp):
    with mock.patch("planning.prep_views.household_today", return_value=SAMPLE_SUNDAY):
        response = owner_client.get(reverse("planning:prep"), {"date": "not-a-date"})
    assert response.status_code == 200
    assert "Sun, Dec 13" in response.content.decode()


# ---------- Checking steps ----------


def test_check_updates_summary_and_batch_state(owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)
    task = sunday_tasks(sp).first()
    response = owner_client.post(check_url(task), {"checked": "on"}, **HX)
    assert response.status_code == 200
    total = sunday_tasks(sp).count()
    assert f"1 of {total} done" in response.content.decode()
    task.refresh_from_db()
    assert task.checked
    assert CookingBatch.objects.get(pk=task.batch_id).state == BatchState.IN_PROGRESS

    response = owner_client.post(check_url(task), {}, **HX)
    task.refresh_from_db()
    assert not task.checked
    assert f"0 of {total} done" in response.content.decode()


def test_plain_post_redirects_back_to_the_day(owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)
    task = sunday_tasks(sp).first()
    response = owner_client.post(check_url(task), {"checked": "on"})
    assert response.status_code == 302
    assert response["Location"] == page_url(SAMPLE_SUNDAY)


def test_progress_survives_logout_and_login(owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)  # writes the fixture plan's tasks
    first, second = sunday_tasks(sp)[:2]
    for task in (first, second):
        owner_client.post(check_url(task), {"checked": "on"}, **HX)
    owner_client.post(reverse("account_logout"))
    assert owner_client.get(page_url(SAMPLE_SUNDAY)).status_code == 302

    fresh = Client()
    fresh.force_login(sp.household.owner)
    html = get(fresh, SAMPLE_SUNDAY)
    assert checked_ids(html) == {str(first.pk), str(second.pk)}
    assert f"2 of {sunday_tasks(sp).count()} done" in html


def test_last_check_shows_done(owner_client, sp):
    get(owner_client, TUESDAY)
    thaw = PrepTask.objects.get(
        batch__plan=sp.plan, kind=PrepKind.THAW, meal__date=TUESDAY + datetime.timedelta(1)
    )
    response = owner_client.post(check_url(thaw), {"checked": "on"}, **HX)
    assert response.status_code == 204
    assert response["HX-Redirect"] == page_url(TUESDAY)
    html = get(owner_client, TUESDAY)
    assert "Cook day done" in html and "Back to Planner" in html


def test_a_finished_day_reopens_to_fix_one_step(owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)
    tasks = list(sunday_tasks(sp))
    sunday_tasks(sp).update(checked=True)
    done = get(owner_client, SAMPLE_SUNDAY)
    review = page_url(SAMPLE_SUNDAY) + "&amp;review=1"
    assert "Cook day done" in done and "Review steps" in done and review in done

    html = owner_client.get(page_url(SAMPLE_SUNDAY) + "&review=1").content.decode()
    assert "Cook day done" not in html
    assert checked_ids(html) == {str(task.pk) for task in tasks}

    mistaken = tasks[1]
    response = owner_client.post(check_url(mistaken), {"checked": ""}, **HX)
    assert response.status_code == 200
    assert set(sunday_tasks(sp).filter(checked=True)) == set(tasks) - {mistaken}
    assert "Cook day done" not in get(owner_client, SAMPLE_SUNDAY)

    response = owner_client.post(check_url(mistaken), {"checked": "on"}, **HX)
    assert response["HX-Redirect"] == page_url(SAMPLE_SUNDAY)
    assert "Cook day done" in get(owner_client, SAMPLE_SUNDAY)


def test_whole_cook_day_done_counts_fridge_and_frozen(owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)
    sunday_tasks(sp).update(checked=True)
    html = get(owner_client, SAMPLE_SUNDAY)
    assert "Cook day done" in html
    assert "8 meals in the fridge, 2 frozen." in html


# ---------- Scoping and CSRF ----------


@pytest.fixture
def stranger():
    user = get_user_model().objects.create_user(
        username="stranger", email="stranger@example.com", password="pw-12345678"
    )
    Household.objects.create(owner=user, name="Other")
    client = Client()
    client.force_login(user)
    return client


def test_other_household_cannot_check(stranger, owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)
    task = sunday_tasks(sp).first()
    response = stranger.post(check_url(task), {"checked": "on"}, **HX)
    assert response.status_code == 404
    task.refresh_from_db()
    assert not task.checked


def test_other_household_sees_none_of_it(stranger, sp):
    html = get(stranger, SAMPLE_SUNDAY)
    assert "Nothing to prep" in html
    assert "Steamed white rice" not in html


def test_check_needs_csrf(sp):
    client = Client(enforce_csrf_checks=True)
    client.force_login(sp.household.owner)
    client.get(page_url(SAMPLE_SUNDAY))
    task = sunday_tasks(sp).first()
    assert client.post(check_url(task), {"checked": "on"}, **HX).status_code == 403
    task.refresh_from_db()
    assert not task.checked


def test_check_is_post_only(owner_client, sp):
    get(owner_client, SAMPLE_SUNDAY)
    task = sunday_tasks(sp).first()
    assert owner_client.get(check_url(task)).status_code == 405


def test_friday_steps_follow_dependencies(owner_client, sp):
    names = titles(get(owner_client, SAMPLE_FRIDAY))
    assert names.index("Turkey chili (6 servings)") < names.index("Turkey chili")


def test_ingredient_words_have_no_stray_space(owner_client, sp):
    html = get(owner_client, SAMPLE_SUNDAY)
    texts = re.findall(r'<p class="prep-step__text">(.*?)</p>', html, re.S)
    assert any("ingredient-word" in text for text in texts)
    assert not any("\n" in text for text in texts)
