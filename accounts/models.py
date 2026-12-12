from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower
from oauth2_provider.settings import oauth2_settings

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


class AIPlan(models.TextChoices):
    """Which Callie limits a household gets (docs/ai.md#limits). Every household starts on the
    free trial; `grant_demo_ai` moves a demo account to the weekly limits."""

    TRIAL = "trial", "Free trial"
    DEMO = "demo", "Demo"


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
    ai_plan = models.CharField(
        max_length=8, choices=AIPlan.choices, default=AIPlan.TRIAL, db_default=AIPlan.TRIAL
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(snacks__lte=MAX_SNACKS), name="accounts_household_snacks_max"
            ),
            models.CheckConstraint(
                condition=models.Q(ai_plan__in=AIPlan.values),
                name="accounts_household_ai_plan_valid",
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


class Role(models.TextChoices):
    """A login's place in a household (docs/accounts.md#roles). The Owner is `Household.owner`;
    Adults and Children are `Membership` rows."""

    OWNER = "owner", "Owner"
    ADULT = "adult", "Adult"
    CHILD = "child", "Child"


MEMBER_ROLES = [(Role.ADULT.value, Role.ADULT.label), (Role.CHILD.value, Role.CHILD.label)]


class Membership(models.Model):
    """A login that joined someone else's household, as an Adult or a Child.

    One per login, so a login belongs to one household at a time. A login that owns a household
    keeps it while it is a member elsewhere; leaving returns it there.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membership"
    )
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="logins")
    role = models.CharField(max_length=8, choices=MEMBER_ROLES, default=Role.ADULT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=[Role.ADULT, Role.CHILD]),
                name="accounts_membership_role_valid",
            ),
        ]

    def __str__(self):
        return f"{self.user} in {self.household} ({self.role})"


class Invite(models.Model):
    """An emailed invite to join a household. Only a hash of the token is stored; the link
    works once, for 7 days, until it is revoked."""

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="invites")
    email = models.EmailField()
    role = models.CharField(max_length=8, choices=MEMBER_ROLES, default=Role.ADULT)
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=[Role.ADULT, Role.CHILD]),
                name="accounts_invite_role_valid",
            ),
        ]

    def __str__(self):
        return f"Invite to {self.household} ({self.role})"

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)


class AgentScope(models.TextChoices):
    READ = "read", "Read only"
    WRITE = "read write", "Read and write"


class ConnectedAgent(models.Model):
    """An MCP client the owner approved on the Connect agent page (docs/ai.md#mcp-server).

    One row per household and OAuth client. `name` is the client's registered name, shown in
    Settings and recorded on each PlanChange it makes. Revoking deletes the client's tokens for
    this household and sets `revoked_at`; approving again clears it.
    """

    household = models.ForeignKey(
        Household, on_delete=models.CASCADE, related_name="connected_agents"
    )
    application = models.ForeignKey(
        oauth2_settings.APPLICATION_MODEL,
        on_delete=models.CASCADE,
        related_name="connected_agents",
    )
    name = models.CharField(max_length=255)
    scope = models.CharField(max_length=16, choices=AgentScope.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["household", "application"],
                name="accounts_connectedagent_one_per_client",
            ),
        ]

    def __str__(self):
        return self.name
