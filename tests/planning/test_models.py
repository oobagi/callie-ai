"""Plan models (#53, train slot M4): every planning constraint on a fresh database, plus the
`workflow` fixture (docs/data.md#planning-migration-constraints)."""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import RestrictedError

from accounts.models import Household
from accounts.scoping import StaleRevision, check_revision
from catalog.models import Ingredient, PrepStep, Recipe, RecipeVersion
from planning.models import (
    CookingBatch,
    Meal,
    MealAllocation,
    MealPlan,
    PlanChange,
    PlanTemplate,
    PrepTask,
    ShoppingItem,
    TemplateMeal,
)

pytestmark = pytest.mark.django_db

SUNDAY = datetime.date(2026, 12, 13)
WEDNESDAY = datetime.date(2026, 12, 16)


@pytest.fixture
def wf():
    """The workflow fixture, with handles on the rows tests poke at."""
    call_command("loaddata", "workflow", verbosity=0)
    plan = MealPlan.objects.get(pk=9001)
    return {
        "household": Household.objects.get(pk=9001),
        "template": PlanTemplate.objects.get(pk=9001),
        "plan": plan,
        "other_plan": MealPlan.objects.get(pk=9002),
        "bowl": RecipeVersion.objects.get(recipe__slug="workflow-rice-bowl"),
        "rice_version": RecipeVersion.objects.get(recipe__slug="workflow-steamed-rice"),
        "rice": Ingredient.objects.get(slug="workflow-white-rice"),
        "meal": plan.meals.order_by("date").first(),
        "batch": plan.batches.get(
            cook_date=SUNDAY, recipe_version__recipe__slug="workflow-rice-bowl"
        ),
        "rice_batch": plan.batches.get(
            cook_date=SUNDAY, recipe_version__recipe__slug="workflow-steamed-rice"
        ),
    }


def rejected(constraint, make):
    """`make` fails on the named database constraint, not on something else."""
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        make()
    assert f'"{constraint}"' in str(error.value)


def other_household(name="other"):
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    return Household.objects.create(owner=user, name=name)


# Workflow fixture


def test_fixture_has_one_complete_workflow(wf):
    household, template = wf["household"], wf["template"]
    assert household.members.count() == 2
    assert wf["bowl"].components.get().child == wf["rice_version"]
    assert template.meals.count() == 3
    plans = MealPlan.objects.filter(source_template=template)
    assert plans.count() == 2
    for plan in plans:
        assert plan.household == household
        assert plan.meals.count() == 3
        assert plan.batches.count() == 4
        assert MealAllocation.objects.filter(batch__plan=plan).count() == 5
        assert PrepTask.objects.filter(batch__plan=plan).count() == 6
        assert plan.shopping_items.count() == 6
    assert ShoppingItem.objects.filter(household=household, plan__isnull=True).count() == 1
    assert wf["plan"].changes.get().before["meals"][1]["slot"] == "dinner"


def test_fixture_reloads_in_place(wf):
    counts = [m.objects.count() for m in (MealPlan, Meal, CookingBatch, ShoppingItem, PrepTask)]
    call_command("loaddata", "workflow", verbosity=0)
    assert counts == [
        m.objects.count() for m in (MealPlan, Meal, CookingBatch, ShoppingItem, PrepTask)
    ]


def test_sunday_and_wednesday_rice_are_independent(wf):
    lines = ShoppingItem.objects.filter(plan=wf["plan"], ingredient=wf["rice"])
    sunday, wednesday = lines.get(cook_date=SUNDAY), lines.get(cook_date=WEDNESDAY)
    assert (sunday.amount, sunday.user_amount, sunday.checked) == (Decimal(150), Decimal(200), True)
    assert (wednesday.amount, wednesday.user_amount, wednesday.checked) == (
        Decimal(75),
        None,
        False,
    )

    wednesday.user_amount = Decimal(90)
    wednesday.save()
    sunday.refresh_from_db()
    assert (sunday.user_amount, sunday.checked) == (Decimal(200), True)


def test_two_placements_are_independent(wf):
    plan, other = wf["plan"], wf["other_plan"]
    assert not ShoppingItem.objects.filter(plan=other, checked=True).exists()
    assert not PrepTask.objects.filter(batch__plan=other, checked=True).exists()
    plan.meals.all().delete()
    assert other.meals.count() == 3
    assert wf["template"].meals.count() == 3


# Saved plans


def test_template_days_and_cook_days(wf):
    household = wf["household"]
    for days in (0, 8):
        rejected(
            "planning_plantemplate_days_range",
            lambda days=days: PlanTemplate.objects.create(household=household, days=days),
        )
    rejected(
        "planning_plantemplate_cook_days_relative",
        lambda: PlanTemplate.objects.create(household=household, days=7, cook_days=[7]),
    )
    PlanTemplate.objects.create(household=household, days=7, cook_days=[0, 6])


def test_only_one_day_templates_hide(wf):
    household = wf["household"]
    rejected(
        "planning_plantemplate_hidden_one_day",
        lambda: PlanTemplate.objects.create(household=household, days=2, is_hidden=True),
    )
    PlanTemplate.objects.create(household=household, days=1, is_hidden=True, is_draft=False)


def test_template_meal_days_and_servings(wf):
    template, bowl = wf["template"], wf["bowl"]
    rejected(
        "planning_templatemeal_day_relative",
        lambda: TemplateMeal.objects.create(
            template=template, recipe_version=bowl, day=7, slot="lunch"
        ),
    )
    rejected(
        "planning_templatemeal_servings_override_positive",
        lambda: TemplateMeal.objects.create(
            template=template, recipe_version=bowl, day=0, slot="lunch", servings_override=0
        ),
    )
    meal = TemplateMeal(template=template, recipe_version=bowl, day=5, slot="lunch")
    with pytest.raises(ValidationError):
        meal.full_clean()


# Dated plans


def test_plan_days(wf):
    household = wf["household"]
    for days in (0, 8):
        rejected(
            "planning_mealplan_days_range",
            lambda days=days: MealPlan.objects.create(
                household=household, start_date=SUNDAY, days=days
            ),
        )


def test_placement_key_is_unique_per_household(wf):
    household, key = wf["household"], uuid.uuid4()
    MealPlan.objects.create(household=household, start_date=SUNDAY, days=1, placement_key=key)
    rejected(
        "planning_mealplan_placement_key_unique",
        lambda: MealPlan.objects.create(
            household=household, start_date=SUNDAY, days=1, placement_key=key
        ),
    )
    MealPlan.objects.create(
        household=other_household(), start_date=SUNDAY, days=1, placement_key=key
    )
    MealPlan.objects.create(household=household, start_date=SUNDAY, days=1)
    MealPlan.objects.create(household=household, start_date=SUNDAY, days=1)


def test_revisions_use_the_scoping_helper(wf):
    for target in (wf["plan"], wf["template"]):
        with transaction.atomic():
            check_revision(target, target.revision)
            with pytest.raises(StaleRevision):
                check_revision(target, target.revision + 1)


def test_meals_record_frozen_and_restrict_their_version(wf):
    meal = wf["meal"]
    assert meal.is_frozen is False
    rejected(
        "planning_meal_servings_override_positive",
        lambda: Meal.objects.filter(pk=meal.pk).update(servings_override=0),
    )
    with pytest.raises(RestrictedError):
        wf["bowl"].delete()


def private_version(household, storage_rule, sealed=True):
    recipe = Recipe.objects.create(
        owner=household, slug="secret", kind="dish", provenance_source="user"
    )
    version = RecipeVersion.objects.create(
        recipe=recipe,
        household=household,
        number=1,
        title="Secret",
        yield_amount=2,
        yield_unit="count",
        storage_rule=storage_rule,
        content_hash="x",
    )
    if sealed:
        version.seal()
    return version


def test_meal_clean_rejects_dates_and_private_recipes_from_elsewhere(wf):
    plan = wf["plan"]
    private = private_version(other_household(), wf["bowl"].storage_rule)
    with pytest.raises(ValidationError, match="another household"):
        Meal(plan=plan, recipe_version=private, date=SUNDAY, slot="lunch").full_clean()
    with pytest.raises(ValidationError):
        Meal(
            plan=plan,
            recipe_version=wf["bowl"],
            date=SUNDAY - datetime.timedelta(days=1),
            slot="lunch",
        ).full_clean()


def test_clean_reports_an_empty_required_field_instead_of_crashing(wf):
    plan, template, version = wf["plan"], wf["template"], wf["bowl"]
    full = {
        PlanTemplate: {"household": wf["household"], "days": 3, "cook_days": [1]},
        TemplateMeal: {
            "template": template,
            "recipe_version": version,
            "day": 0,
            "slot": "lunch",
        },
        MealPlan: {
            "household": wf["household"],
            "start_date": SUNDAY,
            "days": 3,
            "cook_dates": [SUNDAY],
            "source_template": template,
        },
        Meal: {"plan": plan, "recipe_version": version, "date": SUNDAY, "slot": "lunch"},
        CookingBatch: {
            "plan": plan,
            "recipe_version": version,
            "cook_date": SUNDAY + datetime.timedelta(days=1),
            "amount": 1,
        },
    }
    for model, values in full.items():
        model(**values).full_clean()
        for field in values:
            if field in {"cook_dates", "cook_days", "source_template"}:
                continue
            empty = {**values, field: None}
            with pytest.raises(ValidationError) as error:
                model(**empty).full_clean()
            assert field in error.value.message_dict, (model.__name__, field)


def test_clean_skips_checks_that_need_a_missing_link(wf):
    batch, plan = wf["batch"], wf["plan"]
    for row in [
        MealAllocation(meal=wf["meal"], amount=1),
        PrepTask(kind="thaw", meal=wf["meal"]),
        ShoppingItem(plan=plan, cook_date=SUNDAY, ingredient=wf["rice"], amount=1),
    ]:
        with pytest.raises(ValidationError) as error:
            row.full_clean()
        assert error.value.message_dict
    PrepTask(batch=batch, kind="thaw", meal=wf["meal"]).clean()


def test_a_state_change_does_not_reload_the_version(wf, django_assert_num_queries):
    batch = CookingBatch.objects.get(pk=wf["batch"].pk)
    batch.state = "done"
    with django_assert_num_queries(1):
        batch.save(update_fields=["state"])


def test_plans_use_only_sealed_versions(wf):
    plan, template, household = wf["plan"], wf["template"], wf["household"]
    assert wf["bowl"].sealed and wf["rice_version"].sealed
    draft = private_version(household, wf["bowl"].storage_rule, sealed=False)
    rows = [
        Meal(plan=plan, recipe_version=draft, date=SUNDAY, slot="lunch"),
        CookingBatch(plan=plan, recipe_version=draft, cook_date=SUNDAY, amount=1),
        TemplateMeal(template=template, recipe_version=draft, day=0, slot="lunch"),
    ]
    for row in rows:
        with pytest.raises(ValidationError, match="seal it"):
            row.save()
        with pytest.raises(ValidationError, match="seal it"):
            row.full_clean()
    draft.seal()
    for row in rows:
        row.full_clean()
        row.save()


def test_household_delete_cascades_through_its_own_recipes_and_plans(wf):
    household = wf["household"]
    version = private_version(household, wf["bowl"].storage_rule)
    meal = Meal.objects.create(plan=wf["plan"], recipe_version=version, date=SUNDAY, slot="lunch")
    batch = CookingBatch.objects.create(
        plan=wf["plan"], recipe_version=version, cook_date=SUNDAY, amount=1
    )
    MealAllocation.objects.create(batch=batch, meal=meal, amount=1)
    TemplateMeal.objects.create(
        template=wf["template"], recipe_version=version, day=0, slot="lunch"
    )
    household.owner.delete()
    assert not RecipeVersion.objects.filter(pk=version.pk).exists()
    assert not MealPlan.objects.filter(household_id=9001).exists()
    assert not ShoppingItem.objects.filter(household_id=9001).exists()
    assert RecipeVersion.objects.filter(pk=wf["bowl"].pk).exists()


def test_removing_the_saved_plan_keeps_dated_plans(wf):
    wf["template"].delete()
    assert MealPlan.objects.filter(pk__in=[9001, 9002], source_template__isnull=True).count() == 2


# Batches and allocations


def test_batch_identity_is_unique(wf):
    batch = wf["batch"]
    rejected(
        "planning_batch_identity_unique",
        lambda: CookingBatch.objects.create(
            plan=batch.plan,
            recipe_version=batch.recipe_version,
            cook_date=batch.cook_date,
            amount=1,
        ),
    )
    rejected(
        "planning_cookingbatch_amount_positive",
        lambda: CookingBatch.objects.filter(pk=batch.pk).update(amount=0),
    )


def test_allocation_has_exactly_one_consumer(wf):
    batch, rice_batch, meal = wf["batch"], wf["rice_batch"], wf["meal"]
    rejected(
        "planning_allocation_one_consumer",
        lambda: MealAllocation.objects.create(batch=batch, amount=1),
    )
    rejected(
        "planning_allocation_one_consumer",
        lambda: MealAllocation.objects.create(
            batch=rice_batch, meal=meal, consumer_batch=batch, amount=1
        ),
    )
    rejected(
        "planning_allocation_not_self",
        lambda: MealAllocation.objects.create(batch=batch, consumer_batch=batch, amount=1),
    )
    rejected(
        "planning_allocation_meal_unique",
        lambda: MealAllocation.objects.create(batch=batch, meal=meal, amount=1),
    )
    rejected(
        "planning_allocation_batch_unique",
        lambda: MealAllocation.objects.create(batch=rice_batch, consumer_batch=batch, amount=1),
    )
    rejected(
        "planning_allocation_amount_positive",
        lambda: MealAllocation.objects.create(batch=rice_batch, meal=meal, amount=0),
    )
    MealAllocation.objects.create(batch=rice_batch, meal=meal, amount=1)


# Prep tasks


def test_prep_task_kind_matches_its_target(wf):
    batch, meal = wf["rice_batch"], wf["meal"]
    step = PrepStep.objects.filter(version=batch.recipe_version).first()
    rejected(
        "planning_preptask_kind_target", lambda: PrepTask.objects.create(batch=batch, kind="step")
    )
    rejected(
        "planning_preptask_kind_target", lambda: PrepTask.objects.create(batch=batch, kind="thaw")
    )
    rejected(
        "planning_preptask_kind_target",
        lambda: PrepTask.objects.create(batch=batch, kind="step", step=step, meal=meal),
    )
    rejected(
        "planning_preptask_kind_target",
        lambda: PrepTask.objects.create(batch=batch, kind="thaw", step=step, meal=meal),
    )


def test_prep_task_identity_is_unique(wf):
    batch, meal = wf["rice_batch"], wf["meal"]
    step = PrepStep.objects.filter(version=batch.recipe_version).first()
    rejected(
        "planning_preptask_step_unique",
        lambda: PrepTask.objects.create(batch=batch, kind="step", step=step),
    )
    PrepTask.objects.create(batch=batch, kind="thaw", meal=meal)
    rejected(
        "planning_preptask_thaw_unique",
        lambda: PrepTask.objects.create(batch=batch, kind="thaw", meal=meal),
    )
    PrepTask.objects.create(batch=batch, kind="thaw", meal=wf["plan"].meals.last())


# Shopping


def test_shopping_line_identity_is_unique(wf):
    plan, rice = wf["plan"], wf["rice"]

    def line(cook_date):
        return ShoppingItem.objects.create(
            household=plan.household,
            plan=plan,
            cook_date=cook_date,
            ingredient=rice,
            unit_dimension="mass",
            amount=10,
        )

    rejected("planning_shoppingitem_line_unique", lambda: line(SUNDAY))
    rejected("planning_shoppingitem_line_unique", lambda: line(WEDNESDAY))
    line(datetime.date(2026, 12, 14))


def test_computed_lines_need_plan_cook_date_ingredient_and_amount(wf):
    plan, rice, household = wf["plan"], wf["rice"], wf["household"]
    base = {"household": household, "ingredient": rice, "unit_dimension": "mass", "amount": 1}
    rejected(
        "planning_shoppingitem_computed_or_custom",
        lambda: ShoppingItem.objects.create(**base, plan=plan),
    )
    rejected(
        "planning_shoppingitem_computed_or_custom",
        lambda: ShoppingItem.objects.create(**base, cook_date=SUNDAY),
    )
    rejected(
        "planning_shoppingitem_computed_or_custom",
        lambda: ShoppingItem.objects.create(
            household=household, plan=plan, cook_date=SUNDAY, name="Rice", amount=1
        ),
    )
    rejected(
        "planning_shoppingitem_computed_or_custom",
        lambda: ShoppingItem.objects.create(
            household=household, plan=plan, cook_date=SUNDAY, ingredient=rice
        ),
    )
    rejected(
        "planning_shoppingitem_amount_positive",
        lambda: ShoppingItem.objects.create(
            **{**base, "amount": 0}, plan=plan, cook_date=datetime.date(2026, 12, 14)
        ),
    )


def test_household_items_need_a_name_only(wf):
    household = wf["household"]
    rejected(
        "planning_shoppingitem_computed_or_custom",
        lambda: ShoppingItem.objects.create(household=household),
    )
    rejected(
        "planning_shoppingitem_computed_or_custom",
        lambda: ShoppingItem.objects.create(household=household, name="Foil", amount=1),
    )
    rejected(
        "planning_shoppingitem_user_amount_positive",
        lambda: ShoppingItem.objects.create(household=household, name="Foil", user_amount=0),
    )
    ShoppingItem.objects.create(household=household, name="Foil")
    ShoppingItem.objects.create(household=household, name="Foil", user_amount=2, checked=True)


def test_shopping_clean_keeps_lines_in_one_household(wf):
    line = ShoppingItem.objects.filter(plan=wf["plan"]).first()
    line.household = other_household()
    with pytest.raises(ValidationError):
        line.full_clean()


def test_deleting_a_plan_removes_only_its_lines(wf):
    household = wf["household"]
    wf["plan"].delete()
    assert ShoppingItem.objects.filter(household=household, plan__isnull=True).count() == 1
    assert ShoppingItem.objects.filter(plan=wf["other_plan"]).count() == 6


# History


def test_plan_change_targets_exactly_one_plan(wf):
    plan, template = wf["plan"], wf["template"]
    fields = {"source": "manual", "summary": "x", "before": {}}
    rejected("planning_planchange_one_target", lambda: PlanChange.objects.create(**fields))
    rejected(
        "planning_planchange_one_target",
        lambda: PlanChange.objects.create(plan=plan, template=template, **fields),
    )
    PlanChange.objects.create(template=template, **fields)
    PlanChange.objects.create(plan=plan, **fields)
