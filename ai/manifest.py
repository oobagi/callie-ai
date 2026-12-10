"""What the model returns during a generation run (docs/ai.md#generation-pipeline, steps 3-6).

`PlanManifest` is step 3: the meals (day, slot, recipe, eaters), the cook days, and requests for
recipes the shortlist doesn't have. `RecipeBatch` is step 4: a few of those requested recipes,
written out. `DraftRepair` is step 6's one repair call. These shapes only say what the model
asked for. Python checks every ID and limit afterwards (`ai.generation`), and works out every
quantity itself.
"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from catalog.models import Category, ExclusionTag, RecipeKind
from planning.models import MAX_DAYS, MealSlot

# Units the model may write. Python converts each to the ingredient's stored unit.
UnitName = Literal["g", "kg", "oz", "lb", "mL", "L", "tsp", "tbsp", "cup", "fl oz", "qt", "count"]
YieldUnit = Literal["g", "mL", "count"]

Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Amount = Annotated[Decimal, Field(gt=0, le=100_000, max_digits=12, decimal_places=3)]
Day = Annotated[int, Field(ge=0, lt=MAX_DAYS)]


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _UsesRecipe(_Shape):
    """Points at a shortlisted recipe (`recipe_id`) or a requested new one (`new_recipe` key)."""

    recipe_id: int | None = None
    new_recipe: Key | None = None

    @model_validator(mode="after")
    def _one_target(self):
        if (self.recipe_id is None) == (self.new_recipe is None):
            raise ValueError("Give recipe_id or new_recipe, not both.")
        return self


class MealPick(_UsesRecipe):
    """One meal on a relative day. `eaters` are member IDs; empty means everyone requested."""

    day: Day
    slot: MealSlot
    eaters: list[int] = []


class RecipeRequest(_Shape):
    """A recipe the plan needs that the shortlist doesn't have. `key` names it in the manifest."""

    key: Key
    kind: RecipeKind
    title: Title
    brief: Text = ""


class PlanManifest(_Shape):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    cook_days: Annotated[list[Day], Field(min_length=1, max_length=MAX_DAYS)]
    meals: Annotated[list[MealPick], Field(min_length=1, max_length=60)]
    new_recipes: Annotated[list[RecipeRequest], Field(max_length=30)] = []


class IngredientUse(_Shape):
    """An ingredient for one batch. `category` and `exclusion_tags` are guesses, used only when
    the ingredient is new to the household."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    amount: Amount
    unit: UnitName
    category: Category = Category.OTHER
    exclusion_tags: list[ExclusionTag] = []


class ComponentUse(_UsesRecipe):
    """A component for one batch, in the component's own yield dimension."""

    amount: Amount
    unit: UnitName


class StepText(_Shape):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    active_minutes: Annotated[int, Field(ge=0, le=600)] = 0
    hands_off_minutes: Annotated[int, Field(ge=0, le=2880)] = 0


class NewRecipe(_Shape):
    """One requested recipe, written out for one batch.

    Dishes and snacks yield servings (`count`). A component yields grams, millilitres, or a
    count, and `serving_amount` is one serving of it in that unit. `storage` is a storage rule
    slug from the list given; `equipment` lists owned equipment IDs.
    """

    key: Key
    title: Title
    summary: Text = ""
    yield_amount: Amount
    yield_unit: YieldUnit
    serving_amount: Amount | None = None
    storage: Key
    cuisine_tags: Annotated[list[Tag], Field(max_length=6)] = []
    category_tags: Annotated[list[Tag], Field(max_length=6)] = []
    equipment: Annotated[list[int], Field(max_length=10)] = []
    ingredients: Annotated[list[IngredientUse], Field(min_length=1, max_length=30)]
    components: Annotated[list[ComponentUse], Field(max_length=6)] = []
    steps: Annotated[list[StepText], Field(min_length=1, max_length=20)]


class RecipeBatch(_Shape):
    recipes: Annotated[list[NewRecipe], Field(min_length=1, max_length=12)]


class DraftRepair(_Shape):
    """Step 6: the one repair call's answer to a draft's validation errors.

    `manifest` is the whole corrected manifest. `recipes` are only the new recipes added or
    changed; the rest are reused. `impossible` says which requirement can't be met, instead of a
    manifest.
    """

    impossible: Text = ""
    manifest: PlanManifest | None = None
    recipes: Annotated[list[NewRecipe], Field(max_length=12)] = []

    @model_validator(mode="after")
    def _plan_or_reason(self):
        if not self.impossible and self.manifest is None:
            raise ValueError("Give the corrected manifest, or say what's impossible.")
        return self
