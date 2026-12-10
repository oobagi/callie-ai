"""Shared test helpers."""

import datetime
from dataclasses import dataclass

from django.core.management import call_command

from accounts.models import Household, HouseholdMember
from catalog.models import Ingredient, RecipeVersion
from planning.models import Meal, MealPlan, PlanTemplate

SAMPLE_SUNDAY = datetime.date(2026, 12, 13)
SAMPLE_FRIDAY = datetime.date(2026, 12, 18)


@dataclass(frozen=True)
class SamplePlan:
    """Handles on the `sample_plan` fixture (pks 7001 to 7999).

    `versions` and `meals` use the recipe slug without its `sample-` prefix. Named meals:
    `rice_600` and `rice_400` (the two meals the Sunday rice batch feeds), `vegetables_third`
    (third meal sharing roasted vegetables), `freezes`, `cannot_freeze`, and `past_freezer`.
    """

    household: Household
    members: dict[str, HouseholdMember]
    template: PlanTemplate
    plan: MealPlan
    versions: dict[str, RecipeVersion]
    meals: dict[str, Meal]
    raw_rice: Ingredient
    sunday: datetime.date = SAMPLE_SUNDAY
    friday: datetime.date = SAMPLE_FRIDAY

    @property
    def rice(self):
        """The steamed-rice component version."""
        return self.versions["steamed-rice"]

    def rice_batch(self):
        """The Sunday rice batch, once the Engine has built the plan's batches."""
        return self.plan.batches.get(recipe_version=self.rice, cook_date=self.sunday)


def sample_plan():
    """Load the `sample_plan` fixture and return handles on it. Needs the database."""
    call_command("loaddata", "sample_plan", verbosity=0)
    plan = MealPlan.objects.get(pk=7001)
    versions = {
        v.recipe.slug.removeprefix("sample-"): v
        for v in RecipeVersion.objects.filter(recipe__slug__startswith="sample-").select_related(
            "recipe"
        )
    }

    def meal(day, slot):
        return plan.meals.get(date=SAMPLE_SUNDAY + datetime.timedelta(days=day), slot=slot)

    return SamplePlan(
        household=plan.household,
        members={m.name.lower(): m for m in plan.household.members.all()},
        template=plan.source_template,
        plan=plan,
        versions=versions,
        meals={
            "rice_600": meal(0, "dinner"),
            "rice_400": meal(1, "lunch"),
            "vegetables_third": meal(2, "dinner"),
            "past_freezer": meal(3, "dinner"),
            "cannot_freeze": meal(4, "lunch"),
            "freezes": meal(4, "dinner"),
        },
        raw_rice=Ingredient.objects.get(slug="sample-white-rice"),
    )
