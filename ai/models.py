"""AI runs: one row per generation run or agent turn (docs/data.md#entities, docs/ai.md#limits).

A run belongs to one household. Its draft, the plan changes it made, and the rotation week it
drafted all stay inside that household; `save()` refuses a draft from another household.

Run states follow docs/data.md#lifecycle-and-deletion. Queued and running runs hold the
household's AI slot. A user-started run may only start when the slot is free (`start_run`
checks under a household row lock); the partial unique constraint below backs that up in the
database. A run started with `wait=True` (rotation weeks) queues behind the slot instead.
"""

from decimal import Decimal

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from accounts.models import Household
from planning.models import PlanTemplate


class RunKind(models.TextChoices):
    NEW_PLAN = "new_plan", "New plan"
    AGENT_TURN = "agent_turn", "Agent turn"
    ROTATION = "rotation", "Rotation run"


class RunState(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    WAITING = "waiting", "Waiting for confirmation"
    READY = "ready", "Ready"
    ACCEPTED = "accepted", "Accepted"
    DISCARDED = "discarded", "Discarded"
    DONE = "done", "Done"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"


# Runs that hold the household's AI slot.
ACTIVE_STATES = [RunState.QUEUED, RunState.RUNNING]
# Runs that have stopped for good. Polling ends on these.
FINAL_STATES = [
    RunState.READY,
    RunState.ACCEPTED,
    RunState.DISCARDED,
    RunState.DONE,
    RunState.FAILED,
    RunState.CANCELLED,
]
# Kinds that use one of the week's plans.
PLAN_KINDS = [RunKind.NEW_PLAN, RunKind.ROTATION]
# A plan run that ends in one of these gives its plan back.
UNCOUNTED_STATES = [RunState.FAILED, RunState.CANCELLED]


class Conversation(models.Model):
    """The household's Callie chat. `messages` is the model's message history (PydanticAI's
    `ModelMessagesTypeAdapter` JSON), trimmed to a bounded window after each finished turn. What
    the chat shows comes from the turns themselves (`GenerationRun.conversation`)."""

    household = models.OneToOneField(
        Household, on_delete=models.CASCADE, related_name="conversation"
    )
    messages = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Conversation {self.pk} ({self.household})"


class GenerationRun(models.Model):
    """A generation run (new plan or rotation week) or an agent turn.

    - `request` is the frozen request (a `PlanRequest` for plan kinds), as JSON.
    - `week_start` is the Monday of the household-local week the run started in; plan limits
      count by it.
    - `draft` is the unsaved PlanTemplate a generation made. `draft_meta` lists what the draft
      created (`{"recipes": [...], "ingredients": [...]}`), so saving or discarding it can find
      them.
    - `tool_calls` is the log of every tool call: `{"tool", "arguments", "result", "caller"}`.
    - `pending_confirmation` holds the tool calls waiting for the user's yes and the paused
      message history (`ai.turns`). The client never supplies it; Confirm only says yes or no.
    - Agent turns link their `conversation`; `request` holds the message text and the checked
      page context, and `reply` the final answer.
    - Usage (`requests`, `tool_call_count`, tokens, `cost` in USD, `latency_ms`, `model_names`)
      is recorded on every run, finished or not.
    - `job_id` is procrastinate's job. It is internal: pages find a run through its household.
    """

    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="ai_runs")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_runs",
        help_text="Who started it. Empty for scheduled runs.",
    )
    kind = models.CharField(max_length=16, choices=RunKind.choices)
    state = models.CharField(max_length=12, choices=RunState.choices, default=RunState.QUEUED)
    waits_for_slot = models.BooleanField(
        default=False, help_text="Queues behind the household's running job instead of refusing."
    )
    request = models.JSONField(default=dict, blank=True)
    week_start = models.DateField()

    draft = models.OneToOneField(
        PlanTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generation_run",
    )
    draft_meta = models.JSONField(default=dict, blank=True)
    tool_calls = models.JSONField(default=list, blank=True)
    pending_confirmation = models.JSONField(null=True, blank=True)
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="turns",
    )
    reply = models.TextField(blank=True)

    cancel_requested = models.BooleanField(default=False)
    error = models.CharField(max_length=255, blank=True)

    model_names = ArrayField(models.CharField(max_length=100), default=list, blank=True)
    requests = models.PositiveIntegerField(default=0)
    tool_call_count = models.PositiveIntegerField(default=0)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal(0))
    latency_ms = models.PositiveIntegerField(null=True, blank=True)

    job_id = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["household"],
                condition=Q(state__in=ACTIVE_STATES, waits_for_slot=False),
                name="ai_run_one_active_per_household",
                violation_error_message="Callie is already working on a request.",
            ),
            models.CheckConstraint(condition=Q(kind__in=RunKind.values), name="ai_run_kind_valid"),
            models.CheckConstraint(
                condition=Q(state__in=RunState.values), name="ai_run_state_valid"
            ),
            models.CheckConstraint(condition=Q(cost__gte=0), name="ai_run_cost_not_negative"),
            models.CheckConstraint(
                condition=Q(conversation__isnull=True) | Q(kind=RunKind.AGENT_TURN),
                name="ai_run_conversation_only_on_turns",
            ),
        ]
        indexes = [
            models.Index(fields=["household", "state"], name="ai_run_household_state_idx"),
            models.Index(
                fields=["household", "week_start", "kind"], name="ai_run_household_week_idx"
            ),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} {self.pk} ({self.state})"

    def save(self, *args, **kwargs):
        named = kwargs.get("update_fields")
        watched = {
            "draft",
            "draft_id",
            "household",
            "household_id",
            "conversation",
            "conversation_id",
        }
        if named is None or watched & set(named):
            self.check_household()
        super().save(*args, **kwargs)

    @property
    def is_active(self):
        return self.state in ACTIVE_STATES

    @property
    def is_final(self):
        return self.state in FINAL_STATES

    def check_household(self):
        if self.draft_id and self.draft.household_id != self.household_id:
            raise ValidationError({"draft": "That plan belongs to another household."})
        if self.conversation_id and self.conversation.household_id != self.household_id:
            raise ValidationError({"conversation": "That chat belongs to another household."})

    def clean(self):
        self.check_household()
