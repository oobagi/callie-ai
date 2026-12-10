"""The provider evaluation's fixed scenarios (docs/ai.md#provider-evaluation).

`scenarios.json` holds them. Households use the onboarding answers' own schema, so an eval
household is made exactly like a real one. A scenario is either a plan run (`request`, a
`PlanRequest`) or a chat turn (`message`) on a dated plan built from `turn_plan`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from accounts.onboarding import OnboardingAnswers
from planning.models import MealSlot

from ..requests import PlanRequest

PATH = Path(__file__).with_name("scenarios.json")

PLAN = "plan"
TURN = "turn"


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Expect(_Schema):
    """What counts as a pass, beyond the check every scenario gets: no firm exclusion broken.

    Plan runs: `plan` says a valid draft is required (false for impossible asks, where refusing
    is fine). Turns: the end `state`; `tools` that must all land; at least one of `any_tools`;
    `asks`, the tools the turn must pause on; `no_changes`, that nothing may land.
    """

    plan: bool = True
    state: Literal["done", "waiting"] | None = None
    tools: tuple[str, ...] = ()
    any_tools: tuple[str, ...] = ()
    asks: tuple[str, ...] = ()
    no_changes: bool = False


class Scenario(_Schema):
    key: Annotated[str, Field(pattern=r"^[a-z0-9-]+$")]
    about: str
    household: str
    request: PlanRequest | None = None
    message: str | None = None
    # Tools a turn needs; it is skipped until they exist.
    needs_tools: tuple[str, ...] = ()
    expect: Expect = Expect()

    @model_validator(mode="after")
    def _one_kind(self):
        if (self.request is None) == (self.message is None):
            raise ValueError(f"{self.key}: give a request (plan run) or a message (turn).")
        return self

    @property
    def kind(self) -> str:
        return PLAN if self.request is not None else TURN


class TurnPlan(_Schema):
    """The saved plan turn scenarios start from, placed on the next Monday."""

    days: Annotated[int, Field(ge=1, le=7)]
    meals: tuple[MealSlot, ...]
    cook_days: tuple[int, ...]


class Fixtures(_Schema):
    households: dict[str, OnboardingAnswers]
    turn_plan: TurnPlan
    scenarios: tuple[Scenario, ...]

    @model_validator(mode="after")
    def _known(self):
        keys = [scenario.key for scenario in self.scenarios]
        if len(set(keys)) != len(keys):
            raise ValueError("Scenario keys must be unique.")
        for scenario in self.scenarios:
            if scenario.household not in self.households:
                raise ValueError(f"{scenario.key}: unknown household {scenario.household}.")
        return self

    def pick(self, keys: list[str] | None) -> list[Scenario]:
        """The scenarios named in `keys`, in file order; all of them when `keys` is empty."""
        if not keys:
            return list(self.scenarios)
        unknown = set(keys) - {scenario.key for scenario in self.scenarios}
        if unknown:
            raise ValueError(f"Unknown scenario: {', '.join(sorted(unknown))}.")
        return [scenario for scenario in self.scenarios if scenario.key in keys]


def load(path: Path = PATH) -> Fixtures:
    return Fixtures.model_validate(json.loads(path.read_text()))
