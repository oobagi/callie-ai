"""Draft preview, Save, and Discard (#30).

Drafts come from real runs on `AI_MODEL=test` (the scripted models in `ai.scripted`).
"""

import pytest
from django.contrib.auth.models import AnonymousUser

from ai.drafts import DraftNotReady, discard_draft, draft_preview, save_draft
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import start_run
from catalog.models import Equipment, FavoriteRecipe, Ingredient, Recipe, RecipeVersion
from planning.models import ChangeSource, PlanTemplate, TemplateMeal
from planning.services.edits import Actor, ChangeServings, apply_edit
from planning.services.library import DRAFTS, Filters, saved_plans
from planning.services.shopping import grocery_estimate

from . import test_generation
from .test_generation import generate

# The generation tests' fixtures: a household's eaters and a small recipe library.
rule = test_generation.rule
eaters = test_generation.eaters
library = test_generation.library

pytestmark = pytest.mark.django_db(transaction=True)


def owner(household, source=ChangeSource.MANUAL, run=None):
    return Actor(household.owner, source, run=run)


@pytest.fixture
def ready(home, eaters, library):
    run = generate(home)
    assert run.state == RunState.READY, run.error
    return run


@pytest.fixture
def saved(home, library):
    """A saved plan already in the library, which Save and Discard must leave alone."""
    plan = PlanTemplate.objects.create(household=home, name="Old favorite", days=1, cook_days=[0])
    TemplateMeal.objects.create(
        template=plan, recipe_version=library["soup"], day=0, slot="dinner"
    ).eaters.set(home.members.all())
    return plan


def snapshot(plan):
    return (
        plan.name,
        plan.is_draft,
        plan.revision,
        list(plan.meals.values_list("recipe_version_id", "day", "slot")),
    )


def library_state(home):
    return (
        sorted(PlanTemplate.objects.filter(household=home).values_list("pk", "is_draft")),
        sorted(Recipe.objects.values_list("pk", flat=True)),
        sorted(Ingredient.objects.values_list("pk", flat=True)),
    )


# Preview


def test_preview_shows_meals_cook_days_prep_and_groceries(ready, eaters, library):
    preview = draft_preview(ready)

    draft = ready.draft
    assert preview.plan == draft
    assert [day.day for day in preview.days] == [0, 1, 2]
    meals = [meal for day in preview.days for meal in day.meals]
    assert len(meals) == draft.meals.count() == 3
    assert all(meal.servings == 1.5 for meal in meals)  # 1 + 0.5 portion
    assert preview.servings == 4.5
    assert [day.is_cook_day for day in preview.days] == [d in draft.cook_days for d in range(3)]

    assert [cook.day for cook in preview.cook_days] == draft.cook_days
    cooked = [batch for cook in preview.cook_days for batch in cook.batches]
    assert cooked and all(batch.amount > 0 for batch in cooked)
    assert preview.prep and all(day.tasks for day in preview.prep.values())
    assert [(g.ingredient, g.amount) for g in preview.groceries] == [
        (g.ingredient, g.amount) for g in grocery_estimate(draft)
    ]
    assert preview.errors == ()


def test_preview_marks_what_the_run_made(ready, library):
    preview = draft_preview(ready)

    assert [r.pk for r in preview.new_recipes] == ready.draft_meta["recipes"]
    assert [i.pk for i in preview.new_ingredients] == ready.draft_meta["ingredients"]
    new = {
        meal.meal.recipe_version.title for day in preview.days for meal in day.meals if meal.is_new
    }
    assert new == {"Callie's yuzu grain bowl"}


def test_preview_lists_shared_components(ready, library):
    shared = draft_preview(ready).shared_components

    rice = [item for item in shared if item.batch.recipe_version == library["rice"]]
    assert rice, [item.batch.recipe_version.title for item in shared]
    assert len(rice[0].used_in) >= 2


def test_preview_puts_warnings_on_their_meals(ready, library):
    # The household doesn't own a smoker, so the soup's meal warns.
    smoker = Equipment.objects.create(slug="smoker", name="Smoker")
    RecipeVersion.equipment.through.objects.create(recipeversion=library["soup"], equipment=smoker)

    preview = draft_preview(ready)

    assert preview.warnings
    for day in preview.days:
        for meal in day.meals:
            assert [w.meal for w in meal.warnings] == [meal.meal] * len(meal.warnings)
            assert bool(meal.warnings) == (meal.meal.recipe_version == library["soup"])
    on_meals = [w for day in preview.days for meal in day.meals for w in meal.warnings]
    assert sorted(map(id, on_meals)) == sorted(map(id, preview.warnings))


def test_preview_refuses_a_run_without_a_draft(home, eaters, library):
    run = generate(home, prompt="fail-test")
    assert run.state == RunState.FAILED

    with pytest.raises(DraftNotReady):
        draft_preview(run)


# Save


def test_save_clears_the_draft_flag_and_accepts_the_run(ready, home, saved):
    draft = ready.draft
    old = snapshot(saved)

    plan = save_draft(ready, owner(home))

    assert plan == draft
    plan.refresh_from_db()
    ready.refresh_from_db()
    assert not plan.is_draft
    assert plan.revision == 1  # a flag, not plan content
    assert ready.state == RunState.ACCEPTED
    assert ready.draft == plan
    assert plan in [card.template for card in saved_plans(home)]
    assert plan not in [card.template for card in saved_plans(home, Filters(view=DRAFTS))]
    saved.refresh_from_db()
    assert snapshot(saved) == old


def test_saving_twice_returns_the_same_plan(ready, home):
    first = save_draft(ready, owner(home))
    before = library_state(home)

    again = save_draft(GenerationRun.objects.get(pk=ready.pk), owner(home))

    assert again == first
    assert library_state(home) == before
    assert GenerationRun.objects.get(pk=ready.pk).state == RunState.ACCEPTED


def test_callie_can_save_for_the_owner(ready, home):
    plan = save_draft(ready, owner(home, ChangeSource.CALLIE, run=ready))

    assert not PlanTemplate.objects.get(pk=plan.pk).is_draft


def test_save_keeps_edits_made_to_the_draft(ready, home):
    meal = ready.draft.meals.first()
    apply_edit(ready.draft, ChangeServings(meal, 3), 1, owner(home))

    plan = save_draft(ready, owner(home))

    assert plan.meals.get(pk=meal.pk).servings_override == 3


@pytest.mark.parametrize("who", ["other household", "signed out"])
def test_save_rechecks_the_actor(ready, home, other, who):
    actor = owner(other) if who == "other household" else Actor(AnonymousUser(), "manual")
    before = library_state(home)

    with pytest.raises(GenerationRun.DoesNotExist):
        save_draft(ready, actor)
    with pytest.raises(GenerationRun.DoesNotExist):
        discard_draft(ready, actor)

    assert library_state(home) == before
    assert GenerationRun.objects.get(pk=ready.pk).state == RunState.READY


def test_save_rechecks_the_drafts_household(ready, home, other):
    PlanTemplate.objects.filter(pk=ready.draft_id).update(household=other)

    with pytest.raises(DraftNotReady):
        save_draft(ready, owner(home))
    with pytest.raises(DraftNotReady):
        discard_draft(ready, owner(home))

    assert PlanTemplate.objects.get(pk=ready.draft_id).is_draft
    assert GenerationRun.objects.get(pk=ready.pk).state == RunState.READY


def test_failed_run_saves_and_discards_nothing(home, eaters, library, saved):
    run = generate(home, prompt="fail-test")
    before = library_state(home)

    with pytest.raises(DraftNotReady):
        save_draft(run, owner(home))
    with pytest.raises(DraftNotReady):
        discard_draft(run, owner(home))

    assert library_state(home) == before
    assert GenerationRun.objects.get(pk=run.pk).state == RunState.FAILED


# Discard


def test_discard_deletes_the_draft_and_what_the_run_made(ready, home, library, saved):
    made_recipes = ready.draft_meta["recipes"]
    made_ingredients = ready.draft_meta["ingredients"]
    assert made_recipes and made_ingredients
    draft_id = ready.draft_id
    old = snapshot(saved)

    discard_draft(ready, owner(home))

    ready.refresh_from_db()
    assert ready.state == RunState.DISCARDED
    assert ready.draft is None
    assert not PlanTemplate.objects.filter(pk=draft_id).exists()
    assert not Recipe.objects.filter(pk__in=made_recipes).exists()
    assert not Ingredient.objects.filter(pk__in=made_ingredients).exists()
    # The shared catalog and the library stay.
    assert all(Recipe.objects.filter(pk=v.recipe_id).exists() for v in library.values())
    saved.refresh_from_db()
    assert snapshot(saved) == old


def test_discarding_twice_does_nothing(ready, home):
    discard_draft(ready, owner(home))
    before = library_state(home)

    discard_draft(GenerationRun.objects.get(pk=ready.pk), owner(home))

    assert library_state(home) == before
    assert GenerationRun.objects.get(pk=ready.pk).state == RunState.DISCARDED


def test_discard_keeps_made_recipes_used_elsewhere(ready, home, saved):
    bowl = (
        ready.draft.meals.filter(recipe_version__recipe_id__in=ready.draft_meta["recipes"])
        .first()
        .recipe_version
    )
    TemplateMeal.objects.create(template=saved, recipe_version=bowl, day=0, slot="lunch")

    discard_draft(ready, owner(home))

    assert Recipe.objects.filter(pk=bowl.recipe_id).exists()
    # Its new sauce and the sauce's new ingredient stay with it.
    assert Ingredient.objects.filter(pk__in=ready.draft_meta["ingredients"]).count() == len(
        ready.draft_meta["ingredients"]
    )
    assert GenerationRun.objects.get(pk=ready.pk).state == RunState.DISCARDED


def test_discard_keeps_a_favorited_recipe(ready, home):
    favorite = Recipe.objects.get(pk=ready.draft_meta["recipes"][-1])
    FavoriteRecipe.objects.create(household=home, recipe=favorite)

    discard_draft(ready, owner(home))

    assert Recipe.objects.filter(pk=favorite.pk).exists()


def test_saved_run_cant_be_discarded(ready, home):
    plan = save_draft(ready, owner(home))

    with pytest.raises(DraftNotReady):
        discard_draft(ready, owner(home))

    plan.refresh_from_db()
    assert not plan.is_draft
    assert Recipe.objects.filter(pk__in=ready.draft_meta["recipes"]).count() == len(
        ready.draft_meta["recipes"]
    )
    assert GenerationRun.objects.get(pk=ready.pk).state == RunState.ACCEPTED


def test_discarded_run_cant_be_saved(ready, home):
    discard_draft(ready, owner(home))

    with pytest.raises(DraftNotReady):
        save_draft(ready, owner(home))
    with pytest.raises(DraftNotReady):
        draft_preview(ready)


def test_a_run_still_working_has_nothing_to_save(home, eaters, library):
    run = start_run(home, RunKind.NEW_PLAN, PlanRequest(days=3, meals=["dinner"]), actor=home.owner)

    with pytest.raises(DraftNotReady, match="still working"):
        draft_preview(run)
    with pytest.raises(DraftNotReady):
        save_draft(run, owner(home))
    with pytest.raises(DraftNotReady):
        discard_draft(run, owner(home))
    assert GenerationRun.objects.get(pk=run.pk).state == RunState.QUEUED
