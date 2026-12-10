"""Typed onboarding answers, kept in the session before the account exists.

`None` means the step was never answered. An empty list means the user answered "none"
(for example "no known allergens"). Both survive the trip to the household.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

SESSION_KEY = "onboarding_answers"
MAX_PEOPLE = 8
MAX_SNACKS = 3

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)]


class Step(StrEnum):
    HOUSEHOLD = "household"
    PEOPLE = "people"
    GOALS = "goals"
    MEALS = "meals"
    DIET = "diet"
    ALLERGENS = "allergens"
    DISLIKES = "dislikes"
    CUISINES = "cuisines"
    COOKING = "cooking"
    REPETITION = "repetition"
    REVIEW = "review"
    ACCOUNT = "account"


class Units(StrEnum):
    METRIC = "metric"
    US = "us"


class Theme(StrEnum):
    LIGHT = "light"
    DARK = "dark"


class Goal(StrEnum):
    SAVE_TIME = "save_time"
    COOK_FEWER = "cook_fewer"
    REDUCE_WASTE = "reduce_waste"
    BUDGET = "budget"
    VARIETY = "variety"


class MealSlot(StrEnum):
    BREAKFAST = "breakfast"
    LUNCH = "lunch"
    DINNER = "dinner"


class Level(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DietEntry(_Schema):
    """A dietary pattern. `firm` entries are requirements; the rest are preferences."""

    name: Text
    firm: bool
    custom: bool = False


class Exclusion(_Schema):
    """An allergen or excluded food. Always firm."""

    name: Text
    custom: bool = False


def _unique(values):
    """Reject the same entry twice, ignoring case."""
    seen = set()
    for value in values or []:
        name = value if isinstance(value, str) else value.name
        if name.casefold() in seen:
            raise ValueError(f"{name} is listed twice.")
        seen.add(name.casefold())
    return values


class Person(_Schema):
    name: Text
    portion_size: Annotated[Decimal, Field(gt=0, le=5, max_digits=4, decimal_places=2)] = Decimal(1)
    diet: list[DietEntry] | None = None
    allergens: list[Exclusion] | None = None
    dislikes: list[Text] | None = None

    @field_validator("diet", "allergens", "dislikes")
    @classmethod
    def _no_duplicates(cls, values):
        return _unique(values)


def _default_people():
    return [Person(name="You")]


class OnboardingAnswers(_Schema):
    """Every onboarding answer. Defaults are the visible defaults from docs/onboarding.md."""

    # Household
    household_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""
    timezone: str = "UTC"
    units: Units = Units.METRIC
    # People: the first person is the account holder.
    people: Annotated[list[Person], Field(min_length=1, max_length=MAX_PEOPLE)] = Field(
        default_factory=_default_people
    )
    # Planning goals
    goals: list[Goal] | None = None
    # Meals and snacks
    meals: Annotated[list[MealSlot], Field(min_length=1)] = Field(
        default_factory=lambda: list(MealSlot)
    )
    snacks: Annotated[int, Field(ge=0, le=MAX_SNACKS)] = 0
    # Household-wide diet, allergens and exclusions, dislikes
    diet: list[DietEntry] | None = None
    allergens: list[Exclusion] | None = None
    dislikes: list[Text] | None = None
    # Cuisines
    cuisines: list[Text] | None = None
    cuisine_notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    # Cooking: slugs of the shared equipment the household has (saved as OwnedEquipment).
    equipment: list[Slug] | None = None
    cook_days: list[Annotated[int, Field(ge=0, le=6)]] | None = None
    effort: Level | None = None
    # Repetition and portions
    repeat_tolerance: Level | None = None
    leftovers: bool | None = None
    # Progress
    completed_steps: list[Step] = Field(default_factory=list)

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError("Choose a valid timezone.")
        return value

    @field_validator("goals", "meals", "equipment", "cook_days", "completed_steps")
    @classmethod
    def _dedupe(cls, values):
        return None if values is None else list(dict.fromkeys(values))

    @field_validator("diet", "allergens", "dislikes", "cuisines")
    @classmethod
    def _no_duplicates(cls, values):
        return _unique(values)

    def next_step(self, done: set[Step] = frozenset()) -> Step | None:
        """The first step not yet completed, or None when every step is done."""
        finished = set(self.completed_steps) | set(done)
        return next((step for step in Step if step not in finished), None)

    @classmethod
    def from_session(cls, session) -> OnboardingAnswers | None:
        data = session.get(SESSION_KEY)
        return None if data is None else cls.model_validate(data)

    def to_session(self, session) -> None:
        session[SESSION_KEY] = self.model_dump(mode="json")
