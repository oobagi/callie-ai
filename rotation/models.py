"""The rotation: one ordered list of plans per household, repeated every week (docs/schedules.md).

Row dates are never stored. Week k counts from `Rotation.started_on` and uses row k mod the list
length (`rotation.services.weeks`). A RotationRun records what happened to one week, once.

Every link stays inside the rotation's household. Services check that; `clean()` repeats it for
admin and tests, and `save()` refuses a link to another household's plan.
"""

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Deferrable, F, Func, IntegerField, Q, Value
from django.db.models.lookups import LessThanOrEqual

from accounts.models import Household
from planning.models import MAX_DAYS, MealPlan, MealSlot, PlanTemplate

MONDAY = 1  # ISO weekday


def _is_monday(field, name):
    return models.CheckConstraint(
        condition=Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__iso_week_day": MONDAY}),
        name=name,
        violation_error_message="Rotation weeks start on Monday.",
    )


def _touches(kwargs, *fields):
    """A full save, or one whose `update_fields` names one of `fields`."""
    named = kwargs.get("update_fields")
    return named is None or bool({*fields, *(f"{f}_id" for f in fields)} & set(named))


def _at_most_once(field, value):
    """`value` appears at most once in the array `field` (cardinality of its positions <= 1)."""
    positions = Func(F(field), Value(value), function="array_positions")
    return LessThanOrEqual(Func(positions, function="cardinality", output_field=IntegerField()), 1)


class RunResult(models.TextChoices):
    PLACED = "placed", "Placed"
    SKIPPED = "skipped", "Skipped"
    DRAFT_WAITING = "draft_waiting", "Draft waiting"
    NOT_APPROVED = "not_approved", "Not approved"
    FAILED = "failed", "Failed"


class Rotation(models.Model):
    """One per household. `started_on` is the Monday of the rotation's first week: the Monday after
    the day it was first turned on (null until then). Turning it off and on again keeps it, so rows
    stay tied to dates.

    Week k uses row k mod length until a row edit. Then the week after the latest decided one
    (started, placed, or drafted) uses the row after the one that week used, in the new order, so
    later weeks move up and decided weeks keep their rows: `anchor_week` is that week and
    `anchor_position` its row (#44).
    """

    household = models.OneToOneField(Household, on_delete=models.CASCADE, related_name="rotation")
    is_on = models.BooleanField(default=False)
    started_on = models.DateField(null=True, blank=True)
    anchor_week = models.DateField(null=True, blank=True)
    anchor_position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            _is_monday("started_on", "rotation_rotation_start_monday"),
            _is_monday("anchor_week", "rotation_rotation_anchor_monday"),
            models.CheckConstraint(
                condition=Q(is_on=False) | Q(started_on__isnull=False),
                name="rotation_rotation_on_has_start",
                violation_error_message="A rotation that is on has a start week.",
            ),
        ]

    def __str__(self):
        return f"Rotation for {self.household}"


class RotationEntry(models.Model):
    """One row: a saved plan (a recipe row points at a hidden 1-day plan), or a Callie request
    (`prompt`, `days`, `meals`) that drafts a fresh plan each time the row comes up.

    `position` is unique per rotation and deferred, so a reorder can swap rows in one transaction.

    Only `clean()` rejects drafts and archived plans (the database can't see the template's flags),
    so the service that adds rows (#44) must check them too.
    """

    rotation = models.ForeignKey(Rotation, on_delete=models.CASCADE, related_name="entries")
    position = models.PositiveSmallIntegerField()
    template = models.ForeignKey(
        PlanTemplate,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="rotation_entries",
    )
    prompt = models.TextField(blank=True)
    days = models.PositiveSmallIntegerField(null=True, blank=True)
    meals = ArrayField(
        models.CharField(max_length=12, choices=MealSlot.choices), null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["rotation", "position", "id"]
        verbose_name_plural = "rotation entries"
        constraints = [
            models.UniqueConstraint(
                fields=["rotation", "position"],
                name="rotation_entry_position_unique",
                deferrable=Deferrable.DEFERRED,
            ),
            models.CheckConstraint(
                condition=Q(
                    template__isnull=False, prompt="", days__isnull=True, meals__isnull=True
                )
                | Q(
                    # A NULL comparison passes a check constraint, so rule NULLs out first.
                    template__isnull=True,
                    days__isnull=False,
                    meals__isnull=False,
                    days__gte=1,
                    days__lte=MAX_DAYS,
                    meals__len__gt=0,
                    meals__contained_by=MealSlot.values,
                )
                & Q(prompt__regex=r"\S"),
                name="rotation_entry_plan_or_callie",
                violation_error_message=(
                    "A row is a saved plan or a Callie request (prompt, 1 to 7 days, meals)."
                ),
            ),
            models.CheckConstraint(
                condition=Q(meals__isnull=True)
                | Q(*(_at_most_once("meals", slot) for slot in MealSlot.values)),
                name="rotation_entry_meals_distinct",
                violation_error_message="Each meal appears once.",
            ),
        ]

    def __str__(self):
        return f"Row {self.position}: {self.template or 'New plan from Callie'}"

    def save(self, *args, **kwargs):
        if _touches(kwargs, "rotation", "template"):
            self.check_household()
        super().save(*args, **kwargs)

    @property
    def is_callie(self):
        return self.template_id is None

    def check_household(self):
        if not (self.template_id and self.rotation_id):
            return
        if self.template.household_id != self.rotation.household_id:
            raise ValidationError({"template": "That plan belongs to another household."})

    def clean(self):
        self.check_household()
        if self.template_id and (self.template.is_draft or self.template.is_archived):
            raise ValidationError(
                {"template": "Drafts and archived plans can't join the rotation."}
            )


class RotationRun(models.Model):
    """What happened to one rotation week. Unique by (rotation, week start), so repeated or
    concurrent runs can't place a week twice.

    `skipped` is the user's choice (the row menu's Skip); missed weeks get result skipped without
    it. `meal_plan` is the dated plan the week placed, read from the plan as `plan.rotation_run`.
    `reason` explains a failed week ("Weekly plan limit reached."). `entry` is the row that made
    the run, so its status stays on that row after a reorder; it's null once the row is removed.
    `generation_run` is the AI run that drafted a Callie row's week, if any.
    """

    rotation = models.ForeignKey(Rotation, on_delete=models.CASCADE, related_name="runs")
    week_start = models.DateField()
    entry = models.ForeignKey(
        RotationEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="runs",
    )
    skipped = models.BooleanField(default=False)
    result = models.CharField(max_length=16, choices=RunResult.choices, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    meal_plan = models.OneToOneField(
        MealPlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rotation_run",
    )
    generation_run = models.OneToOneField(
        "ai.GenerationRun",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rotation_run",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["rotation", "week_start"]
        constraints = [
            models.UniqueConstraint(
                fields=["rotation", "week_start"],
                name="rotation_run_week_unique",
                violation_error_message="This week already has a run.",
            ),
            _is_monday("week_start", "rotation_run_week_monday"),
            models.CheckConstraint(
                condition=Q(skipped=False) | Q(result=RunResult.SKIPPED),
                name="rotation_run_skipped_result",
                violation_error_message="A skipped week has result skipped.",
            ),
            models.CheckConstraint(
                condition=Q(result__in=["", *RunResult.values]),
                name="rotation_run_result_valid",
            ),
        ]

    def __str__(self):
        return f"Week of {self.week_start}: {self.get_result_display() or 'pending'}"

    def save(self, *args, **kwargs):
        if _touches(kwargs, "rotation", "meal_plan", "entry", "generation_run"):
            self.check_household()
        super().save(*args, **kwargs)

    def check_household(self):
        if not self.rotation_id:
            return
        if self.entry_id and self.entry.rotation_id != self.rotation_id:
            raise ValidationError({"entry": "That row belongs to another rotation."})
        if self.meal_plan_id and self.meal_plan.household_id != self.rotation.household_id:
            raise ValidationError({"meal_plan": "That plan belongs to another household."})
        household_id = self.rotation.household_id
        if self.generation_run_id and self.generation_run.household_id != household_id:
            raise ValidationError({"generation_run": "That run belongs to another household."})

    def clean(self):
        self.check_household()
        if self.week_start and self.week_start.isoweekday() != MONDAY:
            raise ValidationError({"week_start": "Rotation weeks start on Monday."})
