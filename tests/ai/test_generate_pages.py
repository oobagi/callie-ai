"""New plan, progress, and preview pages (#36).

Runs use `AI_MODEL=test` (the scripted models), and run in the test by calling `execute_run`.
"""

import datetime
import re
from decimal import Decimal
from html import escape

import pytest
from django.db import connection
from django.test import override_settings
from django.urls import reverse

from ai.drafts import draft_preview
from ai.models import GenerationRun, RunKind, RunState
from ai.runs import start_run
from ai.work import WENT_WRONG, execute_run
from catalog.models import Ingredient, RecipeKind
from planning.models import PlanTemplate, PrepKind
from planning.views_generate import PlanRequestForm

from . import test_generation
from .conftest import make_household
from .test_generation import generate

rule = test_generation.rule
eaters = test_generation.eaters
library = test_generation.library

pytestmark = pytest.mark.django_db(transaction=True)

MONDAY = datetime.date(2030, 1, 7)


@pytest.fixture
def owner(home, client):
    home.cook_days = [6]
    home.meals = ["dinner"]
    home.save()
    client.force_login(home.owner)
    return client


def form_data(members, **fields):
    data = {
        "prompt": "Lots of soup",
        "start": MONDAY.isoformat(),
        "days": "3",
        "meals": ["dinner"],
        "cook_days": ["0", "2"],  # Monday and Wednesday
        "eaters": [str(member.pk) for member in members],
    }
    data.update(fields)
    return data


def ran(run):
    """Run it as the worker would, then drop its queued job, which the worker would finish."""
    execute_run(run.pk)
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM procrastinate_jobs WHERE id = %s", [run.job_id])
    run.refresh_from_db()
    return run


# ---------- Form ----------


def test_form_shows_settings_and_starts_nothing(owner, home, eaters):
    response = owner.get(reverse("planning:generate"))

    assert response.status_code == 200
    page = response.content.decode()
    for text in ["Notes for this plan", "Dates", "Meals", "Cook day", "Eating", "Generate plan"]:
        assert text in page
    assert "You'll have 4 of 5 left this week" in page
    assert not GenerationRun.objects.exists()


def test_old_new_plan_url_goes_to_the_form(owner):
    response = owner.get(reverse("planning:plan_new"))
    assert response.status_code == 302
    assert response.url == reverse("planning:generate")


def test_generate_starts_one_run_with_the_request(owner, home, eaters):
    me, kid = eaters

    response = owner.post(reverse("planning:generate"), form_data([kid]))

    run = GenerationRun.objects.get()
    assert response.status_code == 302
    assert response.url == reverse("planning:generate_run", args=[run.pk])
    assert run.kind == RunKind.NEW_PLAN
    assert run.actor == home.owner
    assert run.request["days"] == 3
    assert run.request["meals"] == ["dinner"]
    assert run.request["eaters"] == [kid.pk]
    assert run.request["cook_days"] == [0, 2]
    assert run.request["prompt"] == "Lots of soup"


def test_everyone_ticked_asks_for_everyone(owner, eaters):
    owner.post(reverse("planning:generate"), form_data(eaters))
    assert GenerationRun.objects.get().request["eaters"] == []


def test_cook_days_outside_the_dates_are_refused(owner, eaters):
    response = owner.post(reverse("planning:generate"), form_data(eaters, cook_days=["5"]))

    assert response.status_code == 400
    assert "Pick a cook day inside your dates." in response.content.decode()
    assert not GenerationRun.objects.exists()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("meals", [], "Pick at least one meal."),
        ("eaters", [], "Pick at least one person."),
        ("days", "8", "less than or equal to 7"),
    ],
)
def test_bad_requests_start_nothing(owner, eaters, field, value, message):
    response = owner.post(reverse("planning:generate"), form_data(eaters, **{field: value}))

    assert response.status_code == 400
    assert message in response.content.decode()
    assert not GenerationRun.objects.exists()


def test_relative_cook_days():
    assert PlanRequestForm.relative_cook_days(MONDAY, 7, [6, 2]) == [2, 6]
    assert PlanRequestForm.relative_cook_days(MONDAY, 2, [6]) == []


def test_generate_needs_csrf(home, eaters):
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    client.force_login(home.owner)

    response = client.post(reverse("planning:generate"), form_data(eaters))

    assert response.status_code == 403
    assert not GenerationRun.objects.exists()


def test_signed_out_visitors_go_to_login(client):
    response = client.get(reverse("planning:generate"))
    assert response.status_code == 302
    assert "login" in response.url


# ---------- Limits ----------


def test_already_making_a_plan(owner, home, eaters):
    run = start_run(home, RunKind.NEW_PLAN, {"days": 1, "meals": ["dinner"]}, actor=home.owner)

    page = owner.get(reverse("planning:generate")).content.decode()
    assert "Callie is already making a plan" in page
    assert reverse("planning:generate_run", args=[run.pk]) in page

    response = owner.post(reverse("planning:generate"), form_data(eaters))
    assert response.status_code == 429
    assert GenerationRun.objects.count() == 1


@override_settings(AI_PLANS_PER_WEEK=1)
def test_plan_limit_reached(owner, home, eaters, library):
    ran(generate(home))

    page = owner.get(reverse("planning:generate")).content.decode()
    assert "You've used all 1 plans this week" in page
    assert "Place a saved plan" in page

    response = owner.post(reverse("planning:generate"), form_data(eaters))
    assert response.status_code == 429
    assert "You've used all 1 plans this week" in response.content.decode()
    assert GenerationRun.objects.count() == 1


# ---------- Progress, cancel, and polling ----------


def test_progress_polls_until_the_run_ends(owner, home, eaters, library):
    owner.post(reverse("planning:generate"), form_data(eaters))
    run = GenerationRun.objects.get()
    status_url = reverse("planning:generate_status", args=[run.pk])

    page = owner.get(reverse("planning:generate_run", args=[run.pk])).content.decode()
    assert "Making your plan..." in page
    assert f'hx-get="{status_url}"' in page
    assert "hx-trigger" in page

    polling = owner.get(status_url)
    assert "hx-trigger" in polling.content.decode()
    assert "HX-Redirect" not in polling

    ran(run)
    done = owner.get(status_url)
    assert "hx-trigger" not in done.content.decode()
    assert done["HX-Redirect"] == reverse("planning:generate_run", args=[run.pk])


def test_cancel_a_queued_run(owner, home, eaters, library):
    owner.post(reverse("planning:generate"), form_data(eaters))
    run = GenerationRun.objects.get()

    response = owner.post(reverse("planning:generate_cancel", args=[run.pk]))

    run.refresh_from_db()
    assert response.status_code == 302
    assert run.state == RunState.CANCELLED
    execute_run(run.pk)  # a worker picking it up later does nothing
    run.refresh_from_db()
    assert run.state == RunState.CANCELLED
    assert run.draft is None
    assert not PlanTemplate.objects.exists()

    page = owner.get(reverse("planning:generate_run", args=[run.pk])).content.decode()
    assert "You cancelled this plan" in page
    assert "Try again" in page and "Edit request" in page
    save = owner.post(reverse("planning:generate_save", args=[run.pk]))
    assert save.status_code == 302
    assert not PlanTemplate.objects.exists()


def test_cancel_needs_post(owner, home, eaters):
    run = start_run(home, RunKind.NEW_PLAN, {"days": 1, "meals": ["dinner"]}, actor=home.owner)
    assert owner.get(reverse("planning:generate_cancel", args=[run.pk])).status_code == 405


def test_failed_run_offers_try_again_and_edit_request(owner, home, eaters, library):
    owner.post(reverse("planning:generate"), form_data(eaters, prompt="repair-fail-test"))
    run = ran(GenerationRun.objects.get())
    assert run.state == RunState.FAILED

    page = owner.get(reverse("planning:generate_run", args=[run.pk])).content.decode()
    assert "Callie couldn't finish this plan" in page
    assert reverse("planning:generate_retry", args=[run.pk]) in page
    assert f"{reverse('planning:generate')}?from={run.pk}" in page

    edit = owner.get(reverse("planning:generate"), {"from": run.pk}).content.decode()
    assert "repair-fail-test" in edit

    response = owner.post(reverse("planning:generate_retry", args=[run.pk]))
    retry = GenerationRun.objects.exclude(pk=run.pk).get()
    assert response.url == reverse("planning:generate_run", args=[retry.pk])
    assert retry.request == run.request
    assert retry.state == RunState.QUEUED


def test_provider_trouble_shows_callie_unavailable(owner, home, eaters):
    run = start_run(home, RunKind.NEW_PLAN, {"days": 1, "meals": ["dinner"]}, actor=home.owner)
    GenerationRun.objects.filter(pk=run.pk).update(state=RunState.FAILED, error=WENT_WRONG)

    page = owner.get(reverse("planning:generate_run", args=[run.pk])).content.decode()
    assert "Callie is unavailable right now" in page
    assert "Edit plan myself" in page


def test_retry_only_for_failed_or_cancelled_runs(owner, home, eaters, library):
    run = generate(home)
    owner.post(reverse("planning:generate_retry", args=[run.pk]))
    assert GenerationRun.objects.count() == 1


# ---------- Preview, Save, and Discard ----------


@pytest.fixture
def ready(owner, home, eaters, library):
    owner.post(reverse("planning:generate"), form_data(eaters))
    run = ran(GenerationRun.objects.get())
    assert run.state == RunState.READY, run.error
    return run


def test_preview_shows_the_draft(owner, ready):
    page = owner.get(reverse("planning:generate_run", args=[ready.pk])).content.decode()

    assert "Draft" in page
    assert "Jan 7–9" in page  # the picked dates
    for meal in ready.draft.meals.all():
        assert escape(meal.recipe_version.title) in page
    assert "Cook day" in page
    assert reverse("planning:plan", args=[ready.draft_id]) in page  # Edit
    assert reverse("planning:generate_save", args=[ready.pk]) in page
    assert reverse("planning:generate_discard", args=[ready.pk]) in page
    assert "Save and add to rotation" in page  # #45


def test_preview_names_shared_components_on_their_cook_day(owner, ready, monkeypatch):
    """Scenario 3: "Shared: <component> for <meal> and <meal>." on the cook day card. The test
    model doesn't always share a batch, so one batch is marked shared here."""
    import dataclasses

    from ai.drafts import SharedComponent
    from planning import views_generate

    real = views_generate.draft_preview

    def with_shared(run):
        preview = real(run)
        batch = next(batch for cook in preview.cook_days for batch in cook.batches)
        shared = SharedComponent(batch, ("Taco night", "Burrito bowls"))
        return dataclasses.replace(preview, shared_components=(shared,))

    monkeypatch.setattr(views_generate, "draft_preview", with_shared)
    page = owner.get(reverse("planning:generate_run", args=[ready.pk])).content.decode()

    batch = next(batch for cook in real(ready).cook_days for batch in cook.batches)
    title = escape(batch.recipe_version.title)
    assert f"Shared: {title} for Taco night and Burrito bowls." in page


def test_preview_prep_shows_each_dish_servings(owner, ready):
    """#175: each dish batch's first prep step names its servings, as the Prep page does."""
    page = owner.get(reverse("planning:generate_run", args=[ready.pk])).content.decode()
    prep = page.split('data-plan-panel="prep"')[1].split('data-plan-panel="groceries"')[0]

    preview = draft_preview(ready)
    dishes = {
        id(item.batch): item.batch
        for day in preview.prep.values()
        for item in day.tasks
        if item.kind == PrepKind.STEP
        and item.batch.recipe_version.recipe.kind != RecipeKind.COMPONENT
    }.values()
    assert dishes
    for batch in dishes:
        number = batch.amount.quantize(Decimal("0.1")).normalize()
        label = f"{escape(batch.recipe_version.title)} ({number:f} serving"
        assert prep.count(label) == 1, label
    assert re.search(r"\(\d+(\.\d+)? servings?\)", prep)


def test_preview_marks_new_ingredients(owner, ready):
    made = Ingredient.objects.filter(pk__in=ready.draft_meta["ingredients"])
    assert made  # the scripted run makes at least one

    page = owner.get(reverse("planning:generate_run", args=[ready.pk])).content.decode()

    for ingredient in made:
        assert f"{escape(ingredient.name)} is new: check allergens." in page


def test_save_puts_the_plan_in_the_library(owner, ready):
    response = owner.post(reverse("planning:generate_save", args=[ready.pk]))

    ready.refresh_from_db()
    assert response.url == reverse("planning:plan", args=[ready.draft_id])
    assert ready.state == RunState.ACCEPTED
    assert not ready.draft.is_draft
    # An accepted run's page goes to the saved plan.
    page = owner.get(reverse("planning:generate_run", args=[ready.pk]))
    assert page.url == reverse("planning:plan", args=[ready.draft_id])


def test_discard_deletes_only_the_draft(owner, home, ready):
    kept = PlanTemplate.objects.create(household=home, name="Old favorite", days=1, cook_days=[0])
    draft_id = ready.draft_id

    response = owner.post(reverse("planning:generate_discard", args=[ready.pk]))

    ready.refresh_from_db()
    assert response.url == reverse("planning:saved_plans")
    assert ready.state == RunState.DISCARDED
    assert not PlanTemplate.objects.filter(pk=draft_id).exists()
    assert list(PlanTemplate.objects.filter(household=home)) == [kept]
    page = owner.get(reverse("planning:generate_run", args=[ready.pk])).content.decode()
    assert "This draft is gone" in page


def test_save_and_discard_need_post(owner, ready):
    assert owner.get(reverse("planning:generate_save", args=[ready.pk])).status_code == 405
    assert owner.get(reverse("planning:generate_discard", args=[ready.pk])).status_code == 405


# ---------- Household scoping ----------


@pytest.mark.parametrize(
    ("name", "method"),
    [
        ("generate_run", "get"),
        ("generate_status", "get"),
        ("generate_cancel", "post"),
        ("generate_retry", "post"),
        ("generate_save", "post"),
        ("generate_discard", "post"),
    ],
)
def test_another_households_run_is_a_404(client, ready, name, method):
    stranger = make_household("stranger")
    client.force_login(stranger.owner)

    response = getattr(client, method)(reverse(f"planning:{name}", args=[ready.pk]))

    assert response.status_code == 404
    ready.refresh_from_db()
    assert ready.state == RunState.READY
    assert PlanTemplate.objects.get(pk=ready.draft_id).is_draft


def test_edit_request_from_another_household_is_a_404(client, ready):
    stranger = make_household("stranger")
    client.force_login(stranger.owner)
    response = client.get(reverse("planning:generate"), {"from": ready.pk})
    assert response.status_code == 404


def test_agent_turns_have_no_run_page(owner, home):
    run = GenerationRun.objects.create(
        household=home, kind=RunKind.AGENT_TURN, state=RunState.DONE, week_start=MONDAY
    )
    assert owner.get(reverse("planning:generate_run", args=[run.pk])).status_code == 404
