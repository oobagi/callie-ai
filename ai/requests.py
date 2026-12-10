"""The plan request a user (or a Callie rotation row) submits. Shared by #28 and #57.

It holds only what the request asks for. Household facts (members, exclusions, equipment, goals)
come from the household when the snapshot is built (#28), never from here, and every ID in it is
checked against the household there.
"""

from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from accounts.onboarding import Level
from planning.models import MAX_DAYS, MealSlot

MAX_PROMPT = 500

Prompt = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_PROMPT)]
RelativeDay = Annotated[int, Field(ge=0, lt=MAX_DAYS)]


class PlanRequest(BaseModel):
    """1-7 days, which meals (and snacks) to cover, and an optional prompt.

    `eaters` are member IDs (empty means everyone). `cook_days` are relative days inside the
    plan (empty means the household's cook days). `effort` falls back to the household's.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    days: Annotated[int, Field(ge=1, le=MAX_DAYS)]
    meals: Annotated[list[MealSlot], Field(min_length=1)]
    eaters: list[Annotated[int, Field(gt=0)]] = []
    cook_days: list[RelativeDay] = []
    effort: Level | None = None
    prompt: Prompt = ""

    @field_validator("meals", "eaters", "cook_days")
    @classmethod
    def _no_duplicates(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Each value appears once.")
        return values

    @field_validator("cook_days")
    @classmethod
    def _sorted(cls, values):
        return sorted(values)

    @model_validator(mode="after")
    def _cook_days_inside(self):
        if any(day >= self.days for day in self.cook_days):
            raise ValueError("Cook days fall inside the plan.")
        return self
