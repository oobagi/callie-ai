"""The Rotation page, Add to rotation, Past weeks, draft review, and Today's status (#45).

Dates follow the placement tests: the household is in Los Angeles and "now" is Monday Dec 14,
2026, so the rotation's first week (Dec 21) is the one due.
"""

from html import escape, unescape
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.urls import reverse

from accounts.models import Household
from ai.models import RunKind, RunState
from ai.runs import start_run
from ai.scripted import FAIL_PROMPT
from ai.work import execute_run
from catalog.models import Recipe
from planning.models import PlanState, PlanTemplate
from rotation.models import Rotation, RotationEntry, RotationRun, RunResult
from rotation.services.placement import place_rotation_weeks
from tests.rotation import test_placement
from tests.rotation.test_placement import MONDAY_LA, STARTED, WEEK, rotate, short_plan

sp = test_placement.sp

pytestmark = pytest.mark.django_db

PAGE = "rotation:rotation"


@pytest.fixture(autouse=True)
def now():
    with mock.patch("django.utils.timezone.now", return_value=MONDAY_LA):
        yield


@pytest.fixture(autouse=True)
def empty_queue():
    """procrastinate's tables aren't managed by Django, so clear the jobs a test deferred."""
    yield
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


@pytest.fixture
def owner(sp, client):
    client.force_login(sp.household.owner)
    return client


def html(response):
    """The page's text with entities decoded, so "week's" reads the same from a template or a
    variable."""
    assert response.status_code == 200
    return unescape(response.content.decode())


def get(client, name=PAGE, *args):
    return html(client.get(reverse(name, args=args)))


def post(client, name, *args, follow=True, **data):
    return client.post(reverse(name, args=args), data, follow=follow)


def drafted(sp, prompt="Easy dinners"):
    rotation = rotate(sp, prompt)
    [run] = place_rotation_weeks(MONDAY_LA)
    execute_run(run.generation_run_id)
    run.refresh_from_db()
    return rotation, run


# The page


def test_rows_show_their_weeks_and_results_in_order(sp, owner):
    short = short_plan(sp)
    rotation = rotate(sp, sp.template, short, "Easy dinners")
    place_rotation_weeks(MONDAY_LA)  # week of Dec 21 lands the first row

    page = get(owner)

    assert "Repeat every week" in page
    assert "Callie adds each week's plan to your planner a week ahead." in page
    names = [sp.template.name, "Short", "New plan from Callie"]
    assert [page.index(name) for name in names] == sorted(page.index(name) for name in names)
    assert "Dec 21–27 · On your planner" in page
    assert "Dec 28–Jan 3" in page
    assert "Jan 4–10 · Callie drafts it a week ahead" in page
    assert f"Then it starts over with {sp.template.name}." in page
    assert reverse("rotation:past") in page
    assert reverse("rotation:move", args=[rotation.entries.first().pk]) in page


def test_the_rows_refresh_when_callie_changes_the_rotation(sp, owner):
    entry = rotate(sp, sp.template).entries.first()

    page = get(owner)

    assert page.count('data-callie-refresh="rotation"') == 1
    assert f'data-callie-item="{entry.pk}"' in page


def test_an_empty_rotation_still_refreshes_when_callie_adds_a_plan(owner):
    page = get(owner)

    assert "No rotation yet" in page
    assert page.count('data-callie-refresh="rotation"') == 1


def test_off_dims_the_list_and_the_switch_turns_it_on(sp, owner):
    rotation = rotate(sp, sp.template, is_on=False)

    page = get(owner)
    assert "Off. Nothing new goes on your planner." in page
    assert "rotation-list is-off" in page

    post(owner, "rotation:switch", on="1")
    rotation.refresh_from_db()
    assert rotation.is_on
    assert rotation.runs.filter(result=RunResult.PLACED).exists()  # the due week lands now

    post(owner, "rotation:switch", on="0")
    rotation.refresh_from_db()
    assert not rotation.is_on


def test_an_empty_rotation_shows_the_empty_state_and_never_reads_on(sp, owner):
    Rotation.objects.create(household=sp.household, is_on=True, started_on=STARTED)

    page = get(owner)

    assert "No rotation yet" in page
    assert "Add a few saved plans and Callie puts one on your planner each week." in page
    assert "Repeat every week" not in page
    response = post(owner, "rotation:switch", on="1")
    assert "Add a plan to your rotation first." in html(response)


def test_the_picker_lists_saved_plans_and_callie_first(sp, owner):
    draft = PlanTemplate.objects.create(
        household=sp.household, name="Half done", days=1, is_draft=True
    )
    rotate(sp, sp.template)

    page = get(owner)

    assert page.index("A new plan from Callie") < page.index("Search saved plans")
    assert "What should Callie plan?" in page
    assert f'name="template" value="{sp.template.pk}"' in page
    assert f'name="template" value="{draft.pk}"' not in page


# Adding and Undo


def test_picking_a_plan_adds_it_last_with_undo(sp, owner):
    rotate(sp, sp.template)
    short = short_plan(sp)

    response = post(owner, "rotation:add", template=short.pk, here="1")

    entry = RotationEntry.objects.get(template=short)
    assert entry.position == 1
    page = html(response)
    assert "Added for Dec 28–Jan 3" in page
    undo = reverse("rotation:remove", args=[entry.pk])
    assert f'action="{undo}"' in page

    assert 'name="undo" value="1"' in page

    response = post(owner, "rotation:remove", entry.pk, undo="1")
    assert not RotationEntry.objects.filter(pk=entry.pk).exists()
    assert "Removed from your rotation" in html(response)


def test_undo_twice_does_nothing_and_says_so(sp, owner):
    rotate(sp, sp.template)
    response = post(owner, "rotation:add", template=short_plan(sp).pk, here="1")
    entry = RotationEntry.objects.get(template__name="Short")
    assert "Added for" in html(response)

    post(owner, "rotation:remove", entry.pk, undo="1")
    response = post(owner, "rotation:remove", entry.pk, undo="1")

    assert response.redirect_chain[-1][0] == reverse(PAGE)
    assert "Already removed from your rotation" in html(response)
    assert RotationEntry.objects.count() == 1


def test_a_new_plan_from_callie_uses_the_households_meals(sp, owner):
    post(owner, "rotation:add", prompt="Light dinners", here="1")

    entry = RotationEntry.objects.get()
    assert entry.is_callie
    assert (entry.prompt, entry.days) == ("Light dinners", 7)
    assert entry.meals


def test_add_to_rotation_from_a_plan_page_shows_view_and_undo(sp, owner):
    plan_url = reverse("planning:plan", args=[sp.template.pk])
    plan_page = get(owner, "planning:plan", sp.template.pk)
    assert f'name="template" value="{sp.template.pk}"' in plan_page

    response = post(owner, "rotation:add", template=sp.template.pk, next=plan_url)

    assert response.redirect_chain[-1][0] == plan_url
    entry = RotationEntry.objects.get()
    page = html(response)
    assert "Added to your rotation · Dec 21–27" in page
    assert f'href="{reverse(PAGE)}">View' in page
    assert reverse("rotation:remove", args=[entry.pk]) in page


def test_add_to_rotation_from_a_recipe_makes_a_hidden_plan(sp, owner):
    recipe = Recipe.objects.get(pk=sp.versions["black-bean-quesadillas"].recipe_id)
    recipe_url = reverse("catalog:recipe", args=[recipe.pk])
    assert "Add to rotation" in get(owner, "catalog:recipe", recipe.pk)

    response = post(owner, "rotation:add", recipe=recipe.pk, next=recipe_url)

    entry = RotationEntry.objects.get()
    assert entry.template.is_hidden
    assert "Added to your rotation" in html(response)
    page = get(owner)
    assert f'href="{recipe_url}"' in page  # Open plan opens the recipe


def test_an_outside_next_url_is_ignored(sp, owner):
    response = post(
        owner, "rotation:add", follow=False, template=sp.template.pk, next="https://evil.example/"
    )
    assert response.url == reverse(PAGE)


def test_another_households_rows_are_not_found(sp, owner):
    user = get_user_model().objects.create_user(username="other", email="other@example.com")
    other = Household.objects.create(owner=user, name="Other")
    rotation = Rotation.objects.create(household=other)
    template = PlanTemplate.objects.create(household=other, name="Theirs", days=1)
    entry = RotationEntry.objects.create(rotation=rotation, position=0, template=template)

    assert post(owner, "rotation:remove", entry.pk, follow=False).status_code == 404
    assert post(owner, "rotation:add", follow=False, template=template.pk).status_code == 404
    assert RotationEntry.objects.filter(pk=entry.pk).exists()


# Row edits


def test_dragging_a_row_saves_the_order(sp, owner):
    short = short_plan(sp)
    rotation = rotate(sp, sp.template, short)
    moved = rotation.entries.get(template=short)

    response = owner.post(
        reverse("rotation:move", args=[moved.pk]), {"position": "0"}, HTTP_HX_REQUEST="true"
    )

    page = html(response)
    assert page.strip().startswith('<div id="rotation-list"')
    assert [e.template for e in rotation.entries.order_by("position")] == [short, sp.template]


def test_a_drag_that_cant_be_saved_answers_400_and_queues_no_message(sp, owner):
    rotation = rotate(sp, sp.template, short_plan(sp))
    moved = rotation.entries.get(template__name="Short")

    response = owner.post(
        reverse("rotation:move", args=[moved.pk]), {"position": "5"}, HTTP_HX_REQUEST="true"
    )

    assert response.status_code == 400
    assert response.content.decode() == "Couldn't move that plan. Try again."
    assert moved.position == RotationEntry.objects.get(pk=moved.pk).position
    # Nothing pops up on the next page load: the text is only in rotation.js's toast template.
    assert get(owner).count("Couldn't move") == 1


def test_a_drag_without_htmx_that_fails_says_so(sp, owner):
    rotation = rotate(sp, sp.template, short_plan(sp))
    moved = rotation.entries.get(template__name="Short")

    response = post(owner, "rotation:move", moved.pk, position="x")

    assert "Couldn't move that plan. Try again." in html(response)


def test_skipping_a_week_on_the_planner_asks_first(sp, owner):
    rotation = rotate(sp, sp.template)
    [run] = place_rotation_weeks(MONDAY_LA)
    plan = run.meal_plan

    page = get(owner)
    assert "Skip Dec 21–27?" in page
    assert f"{sp.template.name} comes off your planner for that week." in page

    response = post(owner, "rotation:skip", STARTED.isoformat())
    assert "comes off your planner" in html(response)
    run.refresh_from_db()
    assert not run.skipped

    post(owner, "rotation:skip", STARTED.isoformat(), confirm="1")
    run.refresh_from_db()
    plan.refresh_from_db()
    assert run.skipped and plan.state == PlanState.REMOVED
    page = get(owner)
    assert "Dec 21–27 · Skipped" in page
    assert "Don't skip" in page

    post(owner, "rotation:unskip", STARTED.isoformat())
    assert rotation.runs.get(week_start=STARTED).result == RunResult.PLACED


def test_removing_a_row_moves_later_weeks_up(sp, owner):
    short = short_plan(sp)
    rotation = rotate(sp, sp.template, short)

    post(owner, "rotation:remove", rotation.entries.get(template=sp.template).pk)

    assert list(rotation.entries.values_list("template", flat=True)) == [short.pk]
    assert "Dec 21–27" in get(owner)


# Callie weeks


def test_a_failed_week_shows_the_reason_and_try_again(sp, owner, settings):
    settings.AI_PLANS_PER_WEEK = 0
    rotate(sp, "Easy dinners")
    place_rotation_weeks(MONDAY_LA)

    page = get(owner)
    assert "Dec 21–27 · Couldn't make this week's plan" in page
    assert "Weekly plan limit reached." in page
    retry = reverse("rotation:retry", args=[STARTED.isoformat()])
    assert retry in page

    settings.AI_PLANS_PER_WEEK = 1
    post(owner, "rotation:retry", STARTED.isoformat())
    assert RotationRun.objects.get().result == RunResult.DRAFT_WAITING


def test_a_failed_draft_shows_as_failed_right_away(sp, owner):
    _rotation, run = drafted(sp, FAIL_PROMPT)
    assert run.result == RunResult.DRAFT_WAITING

    page = get(owner)

    run.refresh_from_db()
    assert run.result == RunResult.FAILED
    assert "Couldn't make this week's plan" in page


def test_a_waiting_draft_can_be_reviewed_and_approved(sp, owner):
    _rotation, run = drafted(sp)
    review = reverse("rotation:review", args=[run.pk])

    page = get(owner)
    assert "Dec 21–27 · Draft waiting" in page
    assert f'href="{review}">Review' in page

    page = get(owner, "rotation:review", run.pk)
    assert "Approve" in page
    assert reverse("rotation:approve", args=[run.pk]) in page
    assert "Save and add to rotation" not in page

    response = post(owner, "rotation:approve", run.pk)
    run.refresh_from_db()
    assert run.result == RunResult.PLACED
    assert "Placed on Dec 21–27" in html(response)


def test_discarding_a_waiting_draft_reads_not_approved(sp, owner):
    _rotation, run = drafted(sp)

    post(owner, "rotation:discard", run.pk)

    run.refresh_from_db()
    assert run.generation_run.state == RunState.DISCARDED
    assert run.result == RunResult.NOT_APPROVED
    assert "Dec 21–27 · Not approved" in get(owner)


def test_save_and_add_to_rotation_from_a_preview(sp, owner):
    request = {"prompt": "Easy", "days": 3, "meals": ["dinner"]}
    ai_run = start_run(sp.household, RunKind.NEW_PLAN, request)
    execute_run(ai_run.pk)
    ai_run.refresh_from_db()
    page = get(owner, "planning:generate_run", ai_run.pk)
    assert "Save and add to rotation" in page

    response = post(owner, "rotation:add", run=ai_run.pk)

    entry = RotationEntry.objects.get()
    assert not entry.template.is_draft
    assert response.redirect_chain[-1][0] == reverse("planning:plan", args=[entry.template.pk])
    assert "Added to your rotation" in html(response)


# Past weeks and Today


def test_past_weeks_list_earlier_weeks_and_results(sp, owner):
    rotation = rotate(sp, sp.template, started_on=STARTED - 3 * WEEK)
    RotationRun.objects.create(
        rotation=rotation, week_start=STARTED - 3 * WEEK, result=RunResult.SKIPPED, skipped=True
    )
    RotationRun.objects.create(
        rotation=rotation, week_start=STARTED - 2 * WEEK, result=RunResult.NOT_APPROVED
    )

    page = get(owner, "rotation:past")

    assert page.index("Dec 7–13 · Not approved") < page.index("Nov 30–Dec 6 · Skipped")


def test_today_links_a_waiting_draft_to_review(sp, owner):
    _rotation, run = drafted(sp)

    page = get(owner, "planning:planner")

    review = reverse("rotation:review", args=[run.pk])
    assert f'href="{review}">ready to review' in page


def test_today_shows_a_failed_week_with_try_again(sp, owner, settings):
    settings.AI_PLANS_PER_WEEK = 0
    rotate(sp, "Easy dinners")
    place_rotation_weeks(MONDAY_LA)

    page = get(owner, "planning:planner")

    assert "Couldn't make next week's plan. Weekly plan limit reached." in page
    assert f'href="{reverse(PAGE)}">Try again' in page


def test_a_draft_meals_warning_popup_explains_it_without_an_edit_link():
    """A draft's meals belong to no dated plan yet. Their warning popup (the generate preview and
    a Callie week's Review page) shows the warning and Ask Callie, with no Edit meal link and no
    Remove from planner (an unsaved meal has no id, so that form would 500 the page)."""
    from types import SimpleNamespace

    from django.template import Context, Template
    from django_cotton.compiler_regex import CottonCompiler

    from planning.services.warnings import DIET
    from planning.views_generate import _draft_warning

    popup = Template(
        CottonCompiler().process('<c-planner.meal-popup :item="item" :warning="warning" />')
    )
    version = SimpleNamespace(title="Pad thai")
    message = SimpleNamespace(
        kind=DIET, message="Tue dinner: Pad thai has peanuts.", missing_equipment=()
    )
    warning = _draft_warning(message, SimpleNamespace(recipe_version=version))
    draft = SimpleNamespace(meal=SimpleNamespace(pk=None, plan_id=None, plan=None))
    placed = SimpleNamespace(meal=SimpleNamespace(pk=2, plan_id=7, plan=None))

    page = popup.render(Context({"item": draft, "warning": warning}))
    assert warning["title"] in page
    assert "Pad thai has peanuts." in page
    assert f'href="{escape(warning["ask_url"])}"' in page
    assert "Edit meal" not in page
    assert "Remove from planner" not in page
    page = popup.render(Context({"item": placed, "warning": warning}))
    assert reverse("planning:dated_plan", args=[7]) in page
    assert reverse("planning:meal_remove", args=[2]) in page
