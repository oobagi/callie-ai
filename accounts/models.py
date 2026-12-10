from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower

from .onboarding import MAX_SNACKS, Level, Step, Theme, Units


class User(AbstractUser):
    """Login is by email. Emails are unique regardless of case."""

    email = models.EmailField("email address")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="accounts_user_email_ci_unique",
                violation_error_message="An account with this email already exists.",
            ),
        ]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)


ONBOARDING_DONE = "done"
ONBOARDING_STEPS = [(step.value, step.value.title()) for step in Step] + [(ONBOARDING_DONE, "Done")]


class Household(models.Model):
    """One per owner. Holds household defaults and every onboarding answer.

    List fields are null when the step was never answered and `[]` when the answer was
    an explicit "none".
    """

    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="household"
    )
    name = models.CharField(max_length=80, blank=True)
    timezone = models.CharField(max_length=64, default="UTC")
    units = models.CharField(
        max_length=8, choices=[(u.value, u.name.title()) for u in Units], default=Units.METRIC
    )
    theme = models.CharField(
        max_length=8, choices=[(t.value, t.name.title()) for t in Theme], default=Theme.LIGHT
    )
    goals = models.JSONField(null=True, blank=True)
    meals = models.JSONField(default=list)
    snacks = models.PositiveSmallIntegerField(default=0)
    diet = models.JSONField(null=True, blank=True)
    allergens = models.JSONField(null=True, blank=True)
    dislikes = models.JSONField(null=True, blank=True)
    cuisines = models.JSONField(null=True, blank=True)
    cuisine_notes = models.TextField(blank=True)
    cook_days = models.JSONField(null=True, blank=True)
    effort = models.CharField(
        max_length=8, choices=[(lv.value, lv.name.title()) for lv in Level], blank=True
    )
    repeat_tolerance = models.CharField(
        max_length=8, choices=[(lv.value, lv.name.title()) for lv in Level], blank=True
    )
    leftovers = models.BooleanField(null=True, blank=True)
    onboarding_step = models.CharField(
        max_length=16, choices=ONBOARDING_STEPS, default=Step.HOUSEHOLD
    )
    onboarding_completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(snacks__lte=MAX_SNACKS), name="accounts_household_snacks_max"
            ),
        ]

    def __str__(self):
        return self.name or f"Household {self.pk}"


class HouseholdMember(models.Model):
    """An eater profile, not a login. `is_owner` marks the account holder's own profile."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="members")
    name = models.CharField(max_length=80)
    portion_size = models.DecimalField(max_digits=4, decimal_places=2, default=1)
    is_owner = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)
    diet = models.JSONField(null=True, blank=True)
    allergens = models.JSONField(null=True, blank=True)
    dislikes = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["household"],
                condition=models.Q(is_owner=True),
                name="accounts_member_one_owner",
                violation_error_message="A household has exactly one owner profile.",
            ),
            models.CheckConstraint(
                condition=models.Q(portion_size__gt=0), name="accounts_member_portion_positive"
            ),
        ]

    def __str__(self):
        return self.name
