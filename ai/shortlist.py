"""The recipe shortlist: a bounded set of compatible recipes for a generation run (docs/ai.md,
generation pipeline step 2).

Compatibility is checked in Python, never by the model:

- Each recipe is used at the household's current version: its own newest sealed edit if it has
  one, else the newest sealed shared version (a seed update never hides an own edit). A recipe
  with no sealed version is left out.
- Firm exclusions are checked against flattened ingredients, nested components included
  (docs/data.md#invariants), by exclusion tag and by matched ingredient.
- A recipe is left out if it, or any component it uses, needs equipment the household
  doesn't have (docs/recipes.md#records).
- A component that is missing, unsealed, or out of reach for this household makes its parent
  incompatible, as does nesting deeper than the graph allows.

Only what the household can see is read (`visible_to`), so another household's private recipes
never appear. Queries are bounded: a fixed number per component level, never one per recipe.
Summaries carry IDs and short facts, not steps or ingredient lines.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from django.db.models import F, Sum
from pydantic import BaseModel, ConfigDict

from accounts.models import Household
from catalog.models import (
    FavoriteRecipe,
    PrepStep,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeKind,
    RecipeVersion,
)
from planning.models import MealSlot
from planning.services.graph import MAX_DEPTH

from .snapshot import RequestSnapshot

MAX_SUMMARIES = 40
# Slots kept for components, so a large library of dishes never crowds them all out and new
# recipes can still nest the household's components.
COMPONENT_SLOTS = 8
# Places kept for breakfast recipes when the request covers breakfast, so dinners never crowd
# them out. Breakfast-only recipes are left out when it doesn't.
BREAKFAST_SLOTS = 6
BREAKFAST = "breakfast"
SUMMARY_CHARS = 160


class RecipeSummary(BaseModel):
    """What the model sees about one candidate recipe. `recipe_id` and `version_id` are the IDs
    the plan manifest refers to."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    recipe_id: int
    version_id: int
    title: str
    kind: RecipeKind
    summary: str = ""
    cuisine_tags: tuple[str, ...] = ()
    category_tags: tuple[str, ...] = ()
    total_minutes: int = 0
    hands_off_minutes: int = 0
    yield_amount: str
    yield_unit: str
    fridge_days: int
    freezes: bool
    freezer_days: int | None = None
    own_edit: bool = False
    favorite: bool = False


def shortlist(snapshot: RequestSnapshot, limit: int = MAX_SUMMARIES) -> list[RecipeSummary]:
    """At most `limit` recipes compatible with the snapshot, best first.

    Order: dishes and snacks before components, then recipes without a disliked ingredient,
    favorites, the household's own recipes and edits, preferred cuisines, then a daily shuffle
    (stable for one household on one day) so a large library rotates instead of always showing
    the same alphabetical first few. Up to COMPONENT_SLOTS of the places go to the best
    components even when there are more dishes than places, and up to BREAKFAST_SLOTS to the
    best breakfast recipes when the request covers breakfast. Snacks are left out when the
    request covers no snacks, and breakfast recipes when it covers no breakfast.
    """
    household = Household.objects.get(pk=snapshot.household_id)
    versions = current_versions(household)
    if MealSlot.SNACK not in snapshot.coverage.meals:
        versions = [v for v in versions if v.recipe.kind != RecipeKind.SNACK]
    wants_breakfast = MealSlot.BREAKFAST in snapshot.coverage.meals
    if not wants_breakfast:
        versions = [v for v in versions if not _is_breakfast(v)]

    graph = _Closure.load(household, versions)
    excluded_tags = set(snapshot.excluded_tags)
    excluded_ingredients = set(snapshot.excluded_ingredient_ids)
    owned = snapshot.equipment_ids
    compatible = [
        version
        for version in versions
        if graph.valid(version.pk)
        and not graph.tags(version.pk) & excluded_tags
        and not graph.ingredient_ids(version.pk) & excluded_ingredients
        and graph.equipment(version.pk) <= owned
    ]

    favorites = set(
        FavoriteRecipe.objects.filter(household=household).values_list("recipe_id", flat=True)
    )
    dislikes = _dislike_words(snapshot)
    cuisines = {name.casefold() for name in snapshot.preferences.cuisines}

    def rank(version: RecipeVersion):
        names = graph.ingredient_names(version.pk)
        disliked = any(word in name for word in dislikes for name in names)
        cuisine_hits = len(cuisines & {tag.casefold() for tag in version.cuisine_tags})
        return (
            version.recipe.kind == RecipeKind.COMPONENT,
            disliked,
            version.recipe_id not in favorites,
            version.household_id is None,
            -cuisine_hits,
            _shuffle_key(household.pk, version.recipe_id),
            version.recipe_id,
        )

    ranked = sorted(compatible, key=rank)
    components = [v for v in ranked if v.recipe.kind == RecipeKind.COMPONENT]
    meals = [v for v in ranked if v.recipe.kind != RecipeKind.COMPONENT]
    kept = min(len(components), COMPONENT_SLOTS, limit)
    room = limit - kept
    if wants_breakfast:
        breakfasts = [v for v in meals if _is_breakfast(v)][: min(BREAKFAST_SLOTS, room)]
        others = [v for v in meals if not _is_breakfast(v)][: room - len(breakfasts)]
        picked = {v.pk for v in breakfasts + others}
        meals = [v for v in meals if v.pk in picked]
        spare = [v for v in ranked if v.recipe.kind != RecipeKind.COMPONENT and v.pk not in picked]
        meals = sorted(meals + spare[: room - len(meals)], key=rank)
    else:
        meals = meals[:room]
    chosen = meals + components[: limit - len(meals)]
    minutes = _minutes([v.pk for v in chosen])
    return [_summary(v, minutes.get(v.pk, (0, 0)), v.recipe_id in favorites) for v in chosen]


def _is_breakfast(version: RecipeVersion) -> bool:
    return BREAKFAST in {tag.casefold() for tag in version.category_tags}


def _shuffle_key(household_id: int, recipe_id: int) -> str:
    """A tie-breaker that is stable for a household within a day and changes day to day."""
    seed = f"{household_id}:{date.today().isoformat()}:{recipe_id}"
    return hashlib.sha256(seed.encode()).hexdigest()


def current_versions(household: Household) -> list[RecipeVersion]:
    """The current sealed version of every recipe the household can see, in one query.

    The household's own edits sort first within a recipe, then the newest number wins.
    """
    return list(
        RecipeVersion.objects.visible_to(household)
        .filter(sealed=True, recipe__in=Recipe.objects.visible_to(household))
        .select_related("recipe", "storage_rule")
        .order_by("recipe_id", F("household_id").asc(nulls_last=True), "-number")
        .distinct("recipe_id")
    )


def _dislike_words(snapshot: RequestSnapshot) -> list[str]:
    words = list(snapshot.preferences.dislikes)
    for member in snapshot.members:
        words += member.dislikes
    return sorted({word.casefold() for word in words if word.strip()})


def _minutes(version_ids: list[int]) -> dict[int, tuple[int, int]]:
    rows = (
        PrepStep.objects.filter(version_id__in=version_ids)
        .values("version_id")
        .annotate(active=Sum("active_minutes"), hands_off=Sum("hands_off_minutes"))
        .order_by()
    )
    return {row["version_id"]: (row["active"] + row["hands_off"], row["hands_off"]) for row in rows}


def _summary(version: RecipeVersion, minutes: tuple[int, int], favorite: bool) -> RecipeSummary:
    rule = version.storage_rule
    text = " ".join(version.summary.split())
    if len(text) > SUMMARY_CHARS:
        text = text[: SUMMARY_CHARS - 1].rstrip() + "…"
    return RecipeSummary(
        recipe_id=version.recipe_id,
        version_id=version.pk,
        title=version.title,
        kind=version.recipe.kind,
        summary=text,
        cuisine_tags=tuple(version.cuisine_tags),
        category_tags=tuple(version.category_tags),
        total_minutes=minutes[0],
        hands_off_minutes=minutes[1],
        yield_amount=format(version.yield_amount.normalize(), "f"),
        yield_unit=version.yield_unit,
        fridge_days=rule.fridge_days,
        freezes=rule.can_freeze,
        freezer_days=rule.freezer_days,
        own_edit=version.household_id is not None,
        favorite=favorite,
    )


@dataclass
class _Closure:
    """Component edges, ingredients, and equipment for a set of versions and everything they
    use, read level by level with a fixed number of queries per level."""

    children: dict[int, set[int]] = field(default_factory=lambda: defaultdict(set))
    broken: set[int] = field(default_factory=set)
    own_tags: dict[int, set[str]] = field(default_factory=lambda: defaultdict(set))
    own_ingredients: dict[int, set[int]] = field(default_factory=lambda: defaultdict(set))
    own_names: dict[int, set[str]] = field(default_factory=lambda: defaultdict(set))
    own_equipment: dict[int, set[int]] = field(default_factory=lambda: defaultdict(set))
    _walked: dict[int, tuple[frozenset[int], int] | None] = field(default_factory=dict)

    @classmethod
    def load(cls, household: Household, roots: list[RecipeVersion]) -> _Closure:
        graph = cls()
        visible = RecipeVersion.objects.visible_to(household)
        components = {v.pk for v in roots if v.recipe.kind == RecipeKind.COMPONENT}
        seen = {v.pk for v in roots}
        frontier = set(seen)
        # A node first found at level MAX_DEPTH + 1 is too deep for every root that reaches it.
        for _ in range(MAX_DEPTH + 1):
            if not frontier:
                break
            rows = RecipeComponent.objects.filter(parent_id__in=frontier).values_list(
                "parent_id", "child_id"
            )
            child_ids = set()
            for parent, child in rows:
                graph.children[parent].add(child)
                child_ids.add(child)
                if child in seen and child not in components:
                    graph.broken.add(parent)  # only components can be used inside a recipe
            new = child_ids - seen
            usable = set(
                visible.filter(
                    pk__in=new, sealed=True, recipe__kind=RecipeKind.COMPONENT
                ).values_list("pk", flat=True)
            )
            components |= usable
            graph.broken |= new - usable
            seen |= new
            frontier = usable
        graph.broken |= frontier

        loaded = seen - graph.broken
        lines = RecipeIngredient.objects.filter(version_id__in=loaded).values_list(
            "version_id", "ingredient_id", "ingredient__name", "ingredient__exclusion_tags"
        )
        for version_id, ingredient_id, name, tags in lines:
            graph.own_ingredients[version_id].add(ingredient_id)
            graph.own_names[version_id].add(name.casefold())
            graph.own_tags[version_id].update(tags)
        through = RecipeVersion.equipment.through.objects.filter(recipeversion_id__in=loaded)
        for version_id, equipment_id in through.values_list("recipeversion_id", "equipment_id"):
            graph.own_equipment[version_id].add(equipment_id)
        return graph

    def _walk(self, root: int) -> tuple[frozenset[int], int] | None:
        """(the version and every component under it, levels below it), or None if any of
        them is broken."""
        if root in self._walked:
            return self._walked[root]
        self._walked[root] = None  # a loop back to here counts as broken
        if root in self.broken:
            return None
        found, depth = {root}, 0
        for child in self.children.get(root, ()):
            below = self._walk(child)
            if below is None:
                return None
            found |= below[0]
            depth = max(depth, below[1] + 1)
        self._walked[root] = (frozenset(found), depth)
        return self._walked[root]

    def valid(self, root: int) -> bool:
        walked = self._walk(root)
        return walked is not None and walked[1] <= MAX_DEPTH

    def _union(self, root: int, table: dict[int, set]) -> set:
        walked = self._walk(root)
        return set().union(*(table.get(key, set()) for key in (walked[0] if walked else ())))

    def tags(self, root: int) -> set[str]:
        return self._union(root, self.own_tags)

    def ingredient_ids(self, root: int) -> set[int]:
        return self._union(root, self.own_ingredients)

    def ingredient_names(self, root: int) -> set[str]:
        return self._union(root, self.own_names)

    def equipment(self, root: int) -> set[int]:
        return self._union(root, self.own_equipment)
