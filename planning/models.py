"""Plans: saved plans (PlanTemplate) and dated plans (MealPlan), with what a dated plan needs to
cook and shop: batches, allocations, prep tasks, shopping lines, and change history.

Everything here belongs to one household, directly or through its plan. Services check that every
reference (recipe version, member, ingredient) is visible to that household; `clean()` methods
repeat the checks for admin and tests. A placed meal keeps the version it was placed with
(docs/data.md#ownership): meals, batches, and saved-plan meals point only at sealed versions, and
their links use RESTRICT, so a version in use can't be deleted on its own while a household delete
still cascades through its plans and private recipes together.
"""

import datetime

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from accounts.models import Household, HouseholdMember
from catalog.models import (
    AMOUNT,
    Category,
    Dimension,
    Ingredient,
    PrepStep,
    RecipeVersion,
)

MAX_DAYS = 7
RELATIVE_DAYS = list(range(MAX_DAYS))


class MealSlot(models.TextChoices):
    BREAKFAST = "breakfast", "Breakfast"
    LUNCH = "lunch", "Lunch"
    DINNER = "dinner", "Dinner"
    SNACK = "snack", "Snack"


class PlanState(models.TextChoices):
    UPCOMING = "upcoming", "Upcoming"
    DONE = "done", "Done"
    REMOVED = "removed", "Removed"


class BatchState(models.TextChoices):
    NOT_STARTED = "not_started", "Not started"
    IN_PROGRESS = "in_progress", "In progress"
    DONE = "done", "Done"


class PrepKind(models.TextChoices):
    STEP = "step", "Recipe step"
    THAW = "thaw", "Thaw"


class ChangeSource(models.TextChoices):
    MANUAL = "manual", "Manual"
    CALLIE = "callie", "Callie"
    CONNECTED_AGENT = "connected_agent", "Connected agent"
    CALENDAR_CLASH = "calendar_clash", "Calendar clash"


def _days_check(model):
    return models.CheckConstraint(
        condition=Q(days__gte=1, days__lte=MAX_DAYS),
        name=f"planning_{model}_days_range",
        violation_error_message="A plan spans 1 to 7 days.",
    )


def _positive(field, model):
    return models.CheckConstraint(
        condition=Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__gt": 0}),
        name=f"planning_{model}_{field}_positive",
    )


def _check_version_visible(version, household_id):
    if version.household_id is not None and version.household_id != household_id:
        raise ValidationError({"recipe_version": "That recipe belongs to another household."})


class UsesSealedVersion:
    """Saving a row that points at an unsealed recipe version fails. Bulk writes skip this."""

    def save(self, *args, **kwargs):
        # A save that names its fields and leaves the version out (a state change) skips the
        # check, so it doesn't load the version row each time.
        fields = kwargs.get("update_fields")
        if fields is None or {"recipe_version", "recipe_version_id"} & set(fields):
            self.check_version_sealed()
        super().save(*args, **kwargs)

    def check_version_sealed(self):
        """A missing version is skipped: the field's own required check reports it."""
        if self.recipe_version_id and not self.recipe_version.sealed:
            raise ValidationError(
                {"recipe_version": "Use a saved recipe version: seal it before planning with it."}
            )


class PlanTemplate(models.Model):
    """A saved plan, or an unsaved AI draft (`is_draft`). Days are relative (0-6), never dates.

    `is_hidden` marks the 1-day plan made when a single recipe is placed or added to the rotation;
    it never shows in Saved plans. `cook_days` are relative days.
    """

    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="plan_templates"
    )
    name = models.CharField(max_length=120, blank=True)
    days = models.PositiveSmallIntegerField()
    cook_days = ArrayField(models.PositiveSmallIntegerField(), default=list, blank=True)
    is_favorite = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)
    is_draft = models.BooleanField(default=False)
    is_hidden = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            _days_check("plantemplate"),
            models.CheckConstraint(
                condition=Q(cook_days__contained_by=RELATIVE_DAYS),
                name="planning_plantemplate_cook_days_relative",
                violation_error_message="Cook days are relative days 0 to 6.",
            ),
            models.CheckConstraint(
                condition=Q(is_hidden=False) | Q(days=1),
                name="planning_plantemplate_hidden_one_day",
                violation_error_message="Only a 1-day plan can be hidden.",
            ),
        ]
        indexes = [
            models.Index(
                fields=["household", "is_draft", "is_archived"], name="planning_template_list_idx"
            ),
        ]

    def __str__(self):
        return self.name or f"Plan {self.pk}"

    def clean(self):
        if self.days is not None and any(day >= self.days for day in self.cook_days or []):
            raise ValidationError({"cook_days": "Cook days fall inside the plan."})


class TemplateMeal(UsesSealedVersion, models.Model):
    """A meal in a saved plan or draft, on a relative day. `slot_index` orders same-slot meals."""

    template = models.ForeignKey(PlanTemplate, on_delete=models.CASCADE, related_name="meals")
    recipe_version = models.ForeignKey(
        RecipeVersion, on_delete=models.RESTRICT, related_name="template_meals"
    )
    day = models.PositiveSmallIntegerField()
    slot = models.CharField(max_length=12, choices=MealSlot.choices)
    slot_index = models.PositiveSmallIntegerField(default=0)
    eaters = models.ManyToManyField(HouseholdMember, blank=True, related_name="template_meals")
    servings_override = models.DecimalField(**AMOUNT, null=True, blank=True)

    class Meta:
        ordering = ["template", "day", "slot", "slot_index", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(day__lt=MAX_DAYS),
                name="planning_templatemeal_day_relative",
                violation_error_message="A saved plan's days are 0 to 6.",
            ),
            _positive("servings_override", "templatemeal"),
        ]
        indexes = [models.Index(fields=["template", "day"], name="planning_tmeal_day_idx")]

    def __str__(self):
        return f"Day {self.day + 1} {self.slot}: {self.recipe_version}"

    def clean(self):
        # Checks that need a missing field are skipped; field validation reports the field.
        if self.template_id:
            if self.day is not None and self.template.days is not None:
                if self.day >= self.template.days:
                    raise ValidationError({"day": "The meal falls outside the plan."})
            if self.recipe_version_id:
                _check_version_visible(self.recipe_version, self.template.household_id)
        self.check_version_sealed()


class MealPlan(models.Model):
    """A dated plan, placed from a saved plan (or a hidden 1-day plan for one recipe).

    It owns its meals, batches, prep progress, and shopping lines; editing it never changes the
    source. `placement_key` makes a repeated placement submit land once per household.
    A rotation week's plan is read through `plan.rotation_run` (#41), not stored here.
    """

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="meal_plans")
    source_template = models.ForeignKey(
        PlanTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="placements",
    )
    name = models.CharField(max_length=120, blank=True, help_text="Copied from the source.")
    start_date = models.DateField()
    days = models.PositiveSmallIntegerField()
    cook_dates = ArrayField(models.DateField(), default=list, blank=True)
    state = models.CharField(max_length=12, choices=PlanState.choices, default=PlanState.UPCOMING)
    revision = models.PositiveIntegerField(default=1)
    placement_key = models.UUIDField(null=True, blank=True, help_text="One per placement submit.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_date", "id"]
        constraints = [
            _days_check("mealplan"),
            models.UniqueConstraint(
                fields=["household", "placement_key"],
                condition=Q(placement_key__isnull=False),
                name="planning_mealplan_placement_key_unique",
                violation_error_message="This placement was already submitted.",
            ),
        ]
        indexes = [
            models.Index(fields=["household", "start_date"], name="planning_plan_start_idx"),
            models.Index(fields=["household", "state"], name="planning_plan_state_idx"),
        ]

    def __str__(self):
        return f"{self.name or 'Plan'} from {self.start_date}"

    @property
    def end_date(self):
        return self.start_date + datetime.timedelta(days=self.days - 1)

    def clean(self):
        if (
            self.household_id
            and self.source_template
            and self.source_template.household_id != self.household_id
        ):
            raise ValidationError({"source_template": "That plan belongs to another household."})
        if (
            self.days
            and self.start_date
            and any(not self.start_date <= day <= self.end_date for day in self.cook_dates or [])
        ):
            raise ValidationError({"cook_dates": "Cook dates fall inside the plan."})


class Meal(UsesSealedVersion, models.Model):
    """A dated meal. `is_frozen` is set by the planner from fridge life (docs/prep.md)."""

    plan = models.ForeignKey(MealPlan, on_delete=models.CASCADE, related_name="meals")
    recipe_version = models.ForeignKey(
        RecipeVersion, on_delete=models.RESTRICT, related_name="meals"
    )
    date = models.DateField()
    slot = models.CharField(max_length=12, choices=MealSlot.choices)
    slot_index = models.PositiveSmallIntegerField(default=0)
    eaters = models.ManyToManyField(HouseholdMember, blank=True, related_name="meals")
    servings_override = models.DecimalField(**AMOUNT, null=True, blank=True)
    is_frozen = models.BooleanField(default=False)

    class Meta:
        ordering = ["date", "slot", "slot_index", "id"]
        constraints = [_positive("servings_override", "meal")]
        indexes = [
            models.Index(fields=["plan", "date"], name="planning_meal_plan_date_idx"),
            models.Index(fields=["date", "slot", "slot_index"], name="planning_meal_slot_idx"),
        ]

    def __str__(self):
        return f"{self.date} {self.slot}: {self.recipe_version}"

    def clean(self):
        # Checks that need a missing field are skipped; field validation reports the field.
        if self.plan_id:
            plan = self.plan
            if self.date and plan.start_date and plan.days:
                if not plan.start_date <= self.date <= plan.end_date:
                    raise ValidationError({"date": "The meal falls outside the plan."})
            if self.recipe_version_id:
                _check_version_visible(self.recipe_version, plan.household_id)
        self.check_version_sealed()


class CookingBatch(UsesSealedVersion, models.Model):
    """One recipe version cooked on one cook date for a dated plan.

    `amount` is the computed output in the version's yield unit. Rebuilds keep rows by
    (plan, recipe version, cook date), so prep checks survive.
    """

    plan = models.ForeignKey(MealPlan, on_delete=models.CASCADE, related_name="batches")
    recipe_version = models.ForeignKey(
        RecipeVersion, on_delete=models.RESTRICT, related_name="batches"
    )
    cook_date = models.DateField()
    amount = models.DecimalField(**AMOUNT)
    state = models.CharField(
        max_length=12, choices=BatchState.choices, default=BatchState.NOT_STARTED
    )

    class Meta:
        ordering = ["plan", "cook_date", "id"]
        verbose_name_plural = "cooking batches"
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "recipe_version", "cook_date"],
                name="planning_batch_identity_unique",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="planning_cookingbatch_amount_positive"
            ),
        ]
        indexes = [models.Index(fields=["plan", "cook_date"], name="planning_batch_date_idx")]

    def __str__(self):
        return f"{self.recipe_version} on {self.cook_date}"

    def clean(self):
        if self.plan_id and self.recipe_version_id:
            _check_version_visible(self.recipe_version, self.plan.household_id)
        self.check_version_sealed()


class MealAllocation(models.Model):
    """Output of `batch` consumed by exactly one meal or one downstream batch.

    `amount` is in the supplying batch's yield unit.
    """

    batch = models.ForeignKey(CookingBatch, on_delete=models.CASCADE, related_name="allocations")
    meal = models.ForeignKey(
        Meal, on_delete=models.CASCADE, null=True, blank=True, related_name="allocations"
    )
    consumer_batch = models.ForeignKey(
        CookingBatch, on_delete=models.CASCADE, null=True, blank=True, related_name="inputs"
    )
    amount = models.DecimalField(**AMOUNT)

    class Meta:
        ordering = ["batch", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(meal__isnull=False, consumer_batch__isnull=True)
                | Q(meal__isnull=True, consumer_batch__isnull=False),
                name="planning_allocation_one_consumer",
                violation_error_message="An allocation feeds one meal or one batch.",
            ),
            models.CheckConstraint(
                condition=~Q(consumer_batch=F("batch")), name="planning_allocation_not_self"
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="planning_allocation_amount_positive"
            ),
            models.UniqueConstraint(
                fields=["batch", "meal"],
                condition=Q(meal__isnull=False),
                name="planning_allocation_meal_unique",
            ),
            models.UniqueConstraint(
                fields=["batch", "consumer_batch"],
                condition=Q(consumer_batch__isnull=False),
                name="planning_allocation_batch_unique",
            ),
        ]

    def __str__(self):
        return f"{self.amount} from {self.batch} to {self.meal or self.consumer_batch}"

    def clean(self):
        consumer = self.meal or self.consumer_batch
        if self.batch_id and consumer is not None and consumer.plan_id != self.batch.plan_id:
            raise ValidationError("An allocation stays inside one plan.")


class PrepTask(models.Model):
    """A checkable prep task for a batch: a recipe step, or thawing a frozen meal.

    Identity is (batch, step) for steps and (batch, meal) for thaws, so checks survive rebuilds.
    """

    batch = models.ForeignKey(CookingBatch, on_delete=models.CASCADE, related_name="prep_tasks")
    kind = models.CharField(max_length=8, choices=PrepKind.choices)
    step = models.ForeignKey(
        PrepStep, on_delete=models.RESTRICT, null=True, blank=True, related_name="prep_tasks"
    )
    meal = models.ForeignKey(
        Meal, on_delete=models.CASCADE, null=True, blank=True, related_name="thaw_tasks"
    )
    checked = models.BooleanField(default=False)

    class Meta:
        ordering = ["batch", "kind", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind=PrepKind.STEP, step__isnull=False, meal__isnull=True)
                | Q(kind=PrepKind.THAW, step__isnull=True, meal__isnull=False),
                name="planning_preptask_kind_target",
                violation_error_message="A step task has a step; a thaw task has a meal.",
            ),
            models.UniqueConstraint(
                fields=["batch", "step"],
                condition=Q(step__isnull=False),
                name="planning_preptask_step_unique",
            ),
            models.UniqueConstraint(
                fields=["batch", "meal"],
                condition=Q(meal__isnull=False),
                name="planning_preptask_thaw_unique",
            ),
        ]

    def __str__(self):
        target = self.step if self.kind == PrepKind.STEP else f"Thaw {self.meal}"
        return f"{self.batch}: {target}"

    def clean(self):
        if not self.batch_id:
            return
        if self.step_id and self.step.version_id != self.batch.recipe_version_id:
            raise ValidationError({"step": "The step belongs to another recipe."})
        if self.meal_id and self.meal.plan_id != self.batch.plan_id:
            raise ValidationError({"meal": "The meal belongs to another plan."})


class ShoppingItem(models.Model):
    """A shopping line. Computed lines belong to one dated plan and one batch cook date; checks
    and `user_amount` apply to that line only, so Sunday's rice and Wednesday's rice stay apart.

    Household-added items have no plan, cook date, ingredient, or computed amount; they use
    `name`. Amounts are in the stored metric unit of `unit_dimension`.
    """

    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="shopping_items"
    )
    plan = models.ForeignKey(
        MealPlan, on_delete=models.CASCADE, null=True, blank=True, related_name="shopping_items"
    )
    cook_date = models.DateField(null=True, blank=True, help_text="Household-local.")
    ingredient = models.ForeignKey(
        Ingredient,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="shopping_items",
    )
    name = models.CharField(max_length=120, blank=True, help_text="Household-added items only.")
    unit_dimension = models.CharField(
        max_length=8, choices=Dimension.choices, default=Dimension.COUNT
    )
    category = models.CharField(max_length=24, choices=Category.choices, default=Category.OTHER)
    amount = models.DecimalField(**AMOUNT, null=True, blank=True, help_text="Computed.")
    user_amount = models.DecimalField(**AMOUNT, null=True, blank=True)
    checked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["cook_date", "category", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    plan__isnull=False,
                    cook_date__isnull=False,
                    ingredient__isnull=False,
                    amount__isnull=False,
                )
                | Q(
                    plan__isnull=True,
                    cook_date__isnull=True,
                    ingredient__isnull=True,
                    amount__isnull=True,
                )
                & ~Q(name=""),
                name="planning_shoppingitem_computed_or_custom",
                violation_error_message=(
                    "A computed line needs a plan, cook date, ingredient, and amount; "
                    "a household item needs only a name."
                ),
            ),
            models.UniqueConstraint(
                fields=["plan", "cook_date", "ingredient", "unit_dimension"],
                condition=Q(plan__isnull=False),
                name="planning_shoppingitem_line_unique",
                violation_error_message="This plan already has this line for that cook date.",
            ),
            _positive("amount", "shoppingitem"),
            _positive("user_amount", "shoppingitem"),
        ]
        indexes = [
            models.Index(fields=["household", "cook_date"], name="planning_shop_date_idx"),
            models.Index(fields=["household", "checked"], name="planning_shop_checked_idx"),
        ]

    def __str__(self):
        return self.name or str(self.ingredient)

    def clean(self):
        if not self.household_id:
            return
        if self.plan_id and self.plan.household_id != self.household_id:
            raise ValidationError({"plan": "That plan belongs to another household."})
        if self.ingredient_id:
            owner = self.ingredient.owner_id
            if owner is not None and owner != self.household_id:
                raise ValidationError(
                    {"ingredient": "That ingredient belongs to another household."}
                )
            if self.unit_dimension != self.ingredient.unit_dimension:
                raise ValidationError({"unit_dimension": "Use the ingredient's dimension."})


class PlanChange(models.Model):
    """One change to a dated plan or a saved plan or draft (exactly one), for History and Undo.

    `before` snapshots the plan's meals and cook dates before the change. `run` is the AI run
    that made it, if any; it stays inside the plan's household. `agent` names the connected
    agent that made it, if any.
    """

    plan = models.ForeignKey(
        MealPlan, on_delete=models.CASCADE, null=True, blank=True, related_name="changes"
    )
    template = models.ForeignKey(
        PlanTemplate, on_delete=models.CASCADE, null=True, blank=True, related_name="changes"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="plan_changes",
    )
    source = models.CharField(max_length=16, choices=ChangeSource.choices)
    summary = models.CharField(max_length=255)
    before = models.JSONField()
    run = models.ForeignKey(
        "ai.GenerationRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="plan_changes",
    )
    agent = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(plan__isnull=False, template__isnull=True)
                | Q(plan__isnull=True, template__isnull=False),
                name="planning_planchange_one_target",
                violation_error_message="A change targets one dated plan or one saved plan.",
            ),
        ]
        indexes = [
            models.Index(fields=["plan", "-created_at"], name="planning_change_plan_idx"),
            models.Index(fields=["template", "-created_at"], name="planning_change_tmpl_idx"),
        ]

    def __str__(self):
        return self.summary

    def save(self, *args, **kwargs):
        named = kwargs.get("update_fields")
        if named is None or {"run", "run_id", "plan", "plan_id", "template", "template_id"} & set(
            named
        ):
            self.check_household()
        super().save(*args, **kwargs)

    def check_household(self):
        target = self.plan if self.plan_id else self.template if self.template_id else None
        if self.run_id and target is not None and self.run.household_id != target.household_id:
            raise ValidationError({"run": "That run belongs to another household."})

    def clean(self):
        self.check_household()
