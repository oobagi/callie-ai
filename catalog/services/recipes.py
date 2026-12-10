"""Recipes as one household sees them: list, detail, favorites, and private edits.

Every read goes through `visible_to(household)`, so another household's recipes, versions, and
ingredients are never listed and look up as 404. Edits never touch a saved version: they build a
new household-private version and seal it (docs/recipes.md#versions-and-edits).
"""

from __future__ import annotations

import datetime
import functools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Max, Q
from django.http import Http404
from django.utils.text import slugify

from accounts.models import Household
from catalog.models import (
    UNIT_FOR_DIMENSION,
    ExclusionTag,
    FavoriteRecipe,
    Ingredient,
    OwnedEquipment,
    PrepStep,
    ProvenanceSource,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeKind,
    RecipeVersion,
    StorageRule,
    hash_content,
)

QUICK_MINUTES = 30


class Show:
    """The list's filter chips."""

    ALL = "all"
    FAVORITES = "favorites"
    MINE = "mine"
    QUICK = "quick"
    FREEZES = "freezes"
    CHOICES = (ALL, FAVORITES, MINE, QUICK, FREEZES)


@dataclass(frozen=True)
class RecipeFilters:
    """`usable_only` drops recipes that need equipment the household doesn't have (pickers)."""

    query: str = ""
    show: str = Show.ALL
    kind: str = ""
    usable_only: bool = False


@dataclass(frozen=True)
class RecipeCard:
    recipe: Recipe
    version: RecipeVersion
    total_minutes: int
    hands_off_minutes: int
    is_favorite: bool
    missing_equipment: tuple = ()

    @property
    def is_private(self) -> bool:
        return self.version.household_id is not None


@dataclass(frozen=True)
class IngredientLine:
    """One ingredient for a recipe page, with the stored per-batch amount."""

    ingredient: Ingredient
    amount: Decimal


@dataclass(frozen=True)
class StepLine:
    text: str
    active_minutes: int = 0
    hands_off_minutes: int = 0
    key: str = ""


@dataclass(frozen=True)
class RecipeChanges:
    """What the edit form changes. Lines are per batch, in the ingredient's own unit.

    Anything left out (summary, equipment, storage, components, tags) carries over.
    """

    title: str
    ingredients: Sequence[IngredientLine]
    steps: Sequence[StepLine]
    yield_amount: Decimal | None = None
    storage_rule: StorageRule | None = None


class RecipeEditError(ValueError):
    pass


def _edit_errors(func):
    """Model validation that slips past the form becomes a RecipeEditError the page shows."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except ValidationError as error:
            raise RecipeEditError(" ".join(error.messages)) from error

    return wrapper


# Reads


def visible_recipes(household: Household):
    """Shared recipes plus the household's own. Never another household's."""
    return Recipe.objects.visible_to(household)


def _latest_versions(household: Household, recipes) -> dict[int, RecipeVersion]:
    """Current sealed version per recipe for this household, keyed by recipe id: its own newest
    edit wins over a newer seed version (same rule as `Recipe.current_version_for`)."""
    versions = (
        RecipeVersion.objects.visible_to(household)
        .filter(recipe__in=recipes, sealed=True)
        .select_related("recipe", "storage_rule")
        .prefetch_related("equipment", "steps")
        .order_by("recipe_id", F("household").desc(nulls_last=True), "-number")
        .distinct("recipe_id")
    )
    return {version.recipe_id: version for version in versions}


def _owned_equipment_ids(household: Household) -> set[int]:
    return set(
        OwnedEquipment.objects.filter(household=household).values_list("equipment_id", flat=True)
    )


def _minutes(version: RecipeVersion) -> tuple[int, int]:
    steps = list(version.steps.all())
    active = sum(step.active_minutes for step in steps)
    hands_off = sum(step.hands_off_minutes for step in steps)
    return active + hands_off, hands_off


def _matches(card: RecipeCard, words: list[str]) -> bool:
    version = card.version
    text = " ".join(
        [version.title, version.summary, *version.cuisine_tags, *version.category_tags]
    ).lower()
    return all(word in text for word in words)


def recipe_list(household: Household, filters: RecipeFilters | None = None) -> list[RecipeCard]:
    """Recipe cards for the household, newest version each, sorted by title."""
    filters = filters or RecipeFilters()
    recipes = visible_recipes(household)
    if filters.kind:
        recipes = recipes.filter(kind=filters.kind)
    if filters.show == Show.MINE:
        recipes = recipes.filter(Q(owner=household) | Q(versions__household=household)).distinct()
    favorites = set(
        FavoriteRecipe.objects.filter(household=household).values_list("recipe_id", flat=True)
    )
    if filters.show == Show.FAVORITES:
        recipes = recipes.filter(pk__in=favorites)

    owned = _owned_equipment_ids(household)
    cards = []
    for version in _latest_versions(household, recipes).values():
        total, hands_off = _minutes(version)
        missing = tuple(item for item in version.equipment.all() if item.pk not in owned)
        cards.append(
            RecipeCard(
                recipe=version.recipe,
                version=version,
                total_minutes=total,
                hands_off_minutes=hands_off,
                is_favorite=version.recipe_id in favorites,
                missing_equipment=missing,
            )
        )

    if filters.usable_only:
        cards = [card for card in cards if not card.missing_equipment]
    if filters.show == Show.QUICK:
        cards = [card for card in cards if card.total_minutes <= QUICK_MINUTES]
    if filters.show == Show.FREEZES:
        cards = [card for card in cards if card.version.storage_rule.can_freeze]
    words = filters.query.lower().split()
    if words:
        cards = [card for card in cards if _matches(card, words)]
    return sorted(cards, key=lambda card: (card.version.title.lower(), card.recipe.pk))


def get_recipe(household: Household, pk) -> tuple[Recipe, RecipeVersion]:
    """The recipe and the version this household uses now (`current_version_for`), or 404."""
    try:
        recipe = visible_recipes(household).get(pk=pk)
    except Recipe.DoesNotExist, ValueError, TypeError:
        raise Http404 from None
    version = recipe.current_version_for(household)
    if version is not None and not version.sealed:
        version = None
    if version is None:
        raise Http404
    return recipe, version


def get_household_ingredient(household: Household, pk) -> Ingredient:
    """A household-only ingredient of this household, or 404. Shared ones can't be edited."""
    try:
        return Ingredient.objects.get(pk=pk, owner=household)
    except Ingredient.DoesNotExist, ValueError, TypeError:
        raise Http404 from None


def usable_ingredients(household: Household):
    return Ingredient.objects.visible_to(household).order_by("name")


def is_favorite(household: Household, recipe: Recipe) -> bool:
    return FavoriteRecipe.objects.filter(household=household, recipe=recipe).exists()


def missing_equipment(household: Household, version: RecipeVersion) -> set[int]:
    """Ids of the version's equipment the household doesn't have."""
    owned = _owned_equipment_ids(household)
    return {item.pk for item in version.equipment.all() if item.pk not in owned}


def version_lines(version: RecipeVersion):
    """Ingredient, component, and step rows of one version, in order."""
    ingredients = list(version.ingredients.select_related("ingredient").order_by("position", "id"))
    components = list(
        version.components.select_related("child", "child__recipe").order_by("position", "id")
    )
    steps = list(version.steps.order_by("position"))
    return ingredients, components, steps


def upcoming_meals(household: Household, recipe: Recipe, today: datetime.date, limit: int = 10):
    """Dated meals from today on that use any version of this recipe."""
    from planning.models import Meal

    return list(
        Meal.objects.filter(
            plan__household=household, recipe_version__recipe=recipe, date__gte=today
        )
        .select_related("plan")
        .order_by("date", "slot", "slot_index", "id")[:limit]
    )


def rotation_weeks(household: Household, recipe: Recipe, today: datetime.date):
    """Rotation rows whose saved plan uses this recipe, each with its next week (#41).

    A fixed number of queries however many rows the rotation has.
    """
    from planning.models import PlanTemplate, TemplateMeal
    from rotation.models import Rotation
    from rotation.services.weeks import row_weeks

    rotation = Rotation.objects.filter(household=household).first()
    if rotation is None:
        return []
    using = set(
        TemplateMeal.objects.filter(
            template__household=household, recipe_version__recipe=recipe
        ).values_list("template_id", flat=True)
    )
    rows = [row for row in row_weeks(rotation, today) if row.entry.template_id in using]
    templates = PlanTemplate.objects.in_bulk({row.entry.template_id for row in rows})
    for row in rows:
        row.entry.template = templates[row.entry.template_id]
    return rows


# Writes


def toggle_favorite(household: Household, recipe: Recipe) -> bool:
    """Favorite or unfavorite a visible recipe. Returns the new state."""
    if not visible_recipes(household).filter(pk=recipe.pk).exists():
        raise Http404
    deleted, _ = FavoriteRecipe.objects.filter(household=household, recipe=recipe).delete()
    if deleted:
        return False
    FavoriteRecipe.objects.get_or_create(household=household, recipe=recipe)
    return True


AMOUNT_STEP = Decimal("0.001")
# RecipeIngredient.amount holds 12 digits with 3 decimals, so a batch line stays under 10**9.
MAX_BATCH_AMOUNT = Decimal(10) ** 9


def _rounded(changes: RecipeChanges) -> RecipeChanges:
    """Batch amounts to the stored precision, so per-serving math never fails a save."""
    lines = [
        IngredientLine(line.ingredient, line.amount.quantize(AMOUNT_STEP, ROUND_HALF_UP))
        for line in changes.ingredients
    ]
    return replace(changes, ingredients=lines)


def _check_ingredients(household: Household, lines: Iterable[IngredientLine]) -> None:
    visible = set(
        Ingredient.objects.visible_to(household)
        .filter(pk__in=[line.ingredient.pk for line in lines])
        .values_list("pk", flat=True)
    )
    for line in lines:
        if line.ingredient.pk not in visible:
            raise Http404
        if line.amount <= 0:
            raise RecipeEditError(f"{line.ingredient.name} needs an amount above zero.")
        if line.amount >= MAX_BATCH_AMOUNT:
            raise RecipeEditError(f"{line.ingredient.name} is more than a batch can hold.")


def _validate_changes(changes: RecipeChanges) -> None:
    if not changes.title.strip():
        raise RecipeEditError("Give the recipe a name.")
    if changes.yield_amount is not None and changes.yield_amount <= 0:
        raise RecipeEditError("A batch needs at least one serving.")
    for step in changes.steps:
        if not step.text.strip():
            raise RecipeEditError("A step needs some text.")
        if step.active_minutes < 0 or step.hands_off_minutes < 0:
            raise RecipeEditError("Minutes can't be negative.")


def _content(version: RecipeVersion, changes: RecipeChanges, components) -> dict:
    return {
        "title": changes.title.strip(),
        "yield": [str(version.yield_amount), version.yield_unit],
        "serving_amount": str(version.serving_amount) if version.serving_amount else None,
        "storage_rule": version.storage_rule_id,
        "ingredients": [[line.ingredient.pk, str(line.amount)] for line in changes.ingredients],
        "components": [[part.child_id, str(part.amount)] for part in components],
        "steps": [
            [step.text, step.active_minutes, step.hands_off_minutes] for step in changes.steps
        ],
    }


def _write_lines(new: RecipeVersion, changes: RecipeChanges, components, old_steps) -> None:
    for position, line in enumerate(changes.ingredients):
        item = RecipeIngredient(
            version=new,
            ingredient=line.ingredient,
            position=position,
            amount=line.amount,
            unit=UNIT_FOR_DIMENSION[line.ingredient.unit_dimension],
        )
        item.full_clean()
        item.save()

    for position, part in enumerate(components):
        RecipeComponent.objects.create(
            parent=new, child=part.child, position=position, amount=part.amount, unit=part.unit
        )

    # Keep step order rules for steps that survive the edit (same key, earlier step still there).
    old_after = {step.key: [dep.key for dep in step.after.all()] for step in old_steps}
    made: dict[str, PrepStep] = {}
    used: set[str] = set()
    for position, step in enumerate(changes.steps):
        key = step.key if step.key and step.key not in used else ""
        if not key:
            key = f"step-{position + 1}"
            while key in used:
                key = f"{key}-x"
        used.add(key)
        made[key] = PrepStep.objects.create(
            version=new,
            key=key,
            position=position,
            text=step.text.strip(),
            active_minutes=step.active_minutes,
            hands_off_minutes=step.hands_off_minutes,
        )
        after = [made[dep] for dep in old_after.get(step.key, []) if dep in made]
        if after:
            made[key].after.set(after)


@transaction.atomic
@_edit_errors
def create_private_version(
    household: Household, version: RecipeVersion, changes: RecipeChanges
) -> RecipeVersion:
    """Save an edit as a new sealed version private to `household`.

    The edited version (a seed or the household's own) is left as it was, so meals already
    planned keep it and other households never see the change.
    """
    if (
        version.household_id not in (None, household.pk)
        or not visible_recipes(household).filter(pk=version.recipe_id).exists()
    ):
        raise Http404
    if not version.sealed:
        raise RecipeEditError("Only a saved version can be edited.")
    changes = _rounded(changes)
    _validate_changes(changes)
    _check_ingredients(household, changes.ingredients)

    # Lock the recipe so two saves can't take the same version number.
    recipe = Recipe.objects.select_for_update().get(pk=version.recipe_id)
    number = (recipe.versions.aggregate(n=Max("number"))["n"] or 0) + 1
    components = list(version.components.order_by("position", "id"))
    old_steps = list(version.steps.prefetch_related("after"))
    yield_amount = version.yield_amount
    if changes.yield_amount is not None and recipe.kind != RecipeKind.COMPONENT:
        yield_amount = changes.yield_amount

    new = RecipeVersion(
        recipe=recipe,
        household=household,
        number=number,
        title=changes.title.strip(),
        summary=version.summary,
        yield_amount=yield_amount,
        yield_unit=version.yield_unit,
        serving_amount=version.serving_amount,
        storage_rule=changes.storage_rule or version.storage_rule,
        cuisine_tags=version.cuisine_tags,
        category_tags=version.category_tags,
        content_hash="",
    )
    new.content_hash = hash_content({"from": version.pk, **_content(new, changes, components)})
    new.full_clean()
    new.save()
    new.equipment.set(version.equipment.all())
    _write_lines(new, changes, components, old_steps)
    new.seal()
    return new


def _unique_slug(household: Household, title: str) -> str:
    base = slugify(title)[:70].strip("-") or "recipe"
    taken = set(
        Recipe.objects.filter(owner=household, slug__startswith=base).values_list("slug", flat=True)
    )
    slug, n = base, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    return slug


@transaction.atomic
@_edit_errors
def create_household_recipe(household: Household, changes: RecipeChanges) -> RecipeVersion:
    """A new dish written by the household, private to it, with its first sealed version."""
    changes = _rounded(changes)
    _validate_changes(changes)
    _check_ingredients(household, changes.ingredients)
    if changes.storage_rule is None:
        raise RecipeEditError("Pick how it keeps.")
    servings = changes.yield_amount or Decimal(4)
    recipe = Recipe.objects.create(
        owner=household,
        slug=_unique_slug(household, changes.title),
        kind=RecipeKind.DISH,
        provenance_source=ProvenanceSource.USER,
    )
    version = RecipeVersion(
        recipe=recipe,
        household=household,
        number=1,
        title=changes.title.strip(),
        yield_amount=servings,
        yield_unit="count",
        storage_rule=changes.storage_rule,
        content_hash="",
    )
    version.content_hash = hash_content({"new": recipe.pk, **_content(version, changes, [])})
    version.full_clean()
    version.save()
    _write_lines(version, changes, [], [])
    version.seal()
    return version


def rename_household_ingredient(household: Household, ingredient: Ingredient, name: str):
    """Rename one of the household's own ingredients. Shared ones are 404."""
    ingredient = get_household_ingredient(household, ingredient.pk)
    name = " ".join(name.split())
    if not name:
        raise RecipeEditError("Give the ingredient a name.")
    ingredient.name = name[:120]
    ingredient.save(update_fields=["name", "updated_at"])
    return ingredient


@transaction.atomic
def update_household_ingredient(
    household: Household, ingredient: Ingredient, name: str, exclusion_tags, category=None
):
    """Rename and retag together: both save, or neither does."""
    rename_household_ingredient(household, ingredient, name)
    return retag_household_ingredient(household, ingredient, exclusion_tags, category=category)


def retag_household_ingredient(
    household: Household, ingredient: Ingredient, exclusion_tags: Iterable[str], category=None
):
    """Fix a household ingredient's allergen and diet tags (and its shopping aisle)."""
    ingredient = get_household_ingredient(household, ingredient.pk)
    tags = list(dict.fromkeys(exclusion_tags))
    unknown = [tag for tag in tags if tag not in ExclusionTag.values]
    if unknown:
        raise RecipeEditError(f"Unknown tag: {', '.join(unknown)}")
    ingredient.exclusion_tags = tags
    fields = ["exclusion_tags", "updated_at"]
    if category is not None:
        ingredient.category = category
        fields.append("category")
    ingredient.full_clean()
    ingredient.save(update_fields=fields)
    return ingredient


__all__ = [
    "IngredientLine",
    "RecipeCard",
    "RecipeChanges",
    "RecipeEditError",
    "RecipeFilters",
    "Show",
    "StepLine",
    "create_household_recipe",
    "create_private_version",
    "get_household_ingredient",
    "get_recipe",
    "is_favorite",
    "missing_equipment",
    "recipe_list",
    "rename_household_ingredient",
    "rotation_weeks",
    "retag_household_ingredient",
    "toggle_favorite",
    "update_household_ingredient",
    "upcoming_meals",
    "usable_ingredients",
    "version_lines",
]
