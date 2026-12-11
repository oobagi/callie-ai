"""Plan warnings: diet conflicts, food safety, and missing equipment (#55).

Warn, don't block or rewrite (docs/decisions.md#principles). `plan_warnings` reads a dated plan,
saved plan, draft, or any `PlanView` and returns warnings with suggested fixes. It saves nothing
and never changes meals.

- **diet:** a meal has a flattened ingredient (nested components included) whose exclusion tags
  break a firm exclusion of one of its eaters, or of the whole household
  (docs/onboarding.md#resolving-requirements). Allergens are always firm; diets only when marked
  firm. Names that map to no tag (custom entries, "Low-carb") can't be checked here.
- **fridge_life:** a meal is eaten past its batch's fridge life and its storage rule can't freeze,
  or it is frozen and past its freezer days (docs/prep.md#storage-guidance). Freezing follows
  `frozen_meals`, as prep does. The fix is "Add a cook day" on the earliest day that keeps the
  meal inside its fridge days.
- **equipment:** a meal's recipe, or a component under it, needs equipment the household doesn't
  have (docs/recipes.md#records).

Meals with plan errors (another household's recipe, an unfinished recipe) are skipped, and only
the household's own eaters are checked, so no warning names another household's data.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from accounts.models import Household
from catalog.models import Equipment, ExclusionTag, OwnedEquipment, RecipeVersion, StorageRule
from planning.models import MealPlan, PlanTemplate
from planning.services.batches import Day, PlanView, ViewMeal, compute_batches
from planning.services.graph import ComponentGraph, GraphValidationError, load_graph
from planning.services.prep import frozen_meals

# Warning kinds.
DIET = "diet"
FRIDGE_LIFE = "fridge_life"
EQUIPMENT = "equipment"

# Fix codes.
ADD_COOK_DAY = "add_cook_day"
EDIT_MEAL = "edit_meal"
ASK_CALLIE = "ask_callie"
EDIT_EQUIPMENT = "edit_equipment"

_MEAT = {"meat", "pork", "beef", "poultry"}
_SEAFOOD = {"fish", "crustacean-shellfish", "mollusc"}

# Onboarding's preset allergens and diets (#33), by normalized name, plus every tag's own value
# and label below. Halal and kosher map only what tags can show; the rest can't be checked.
_TAGS_BY_NAME: dict[str, frozenset[str]] = {
    "peanuts": frozenset({"peanut"}),
    "tree nuts": frozenset({"tree-nut"}),
    "shellfish": frozenset({"crustacean-shellfish", "mollusc"}),
    "eggs": frozenset({"egg"}),
    "dairy": frozenset({"milk"}),
    "vegetarian": frozenset(_MEAT | _SEAFOOD),
    "vegan": frozenset(_MEAT | _SEAFOOD | {"animal-product", "milk", "egg"}),
    "pescatarian": frozenset(_MEAT),
    "gluten free": frozenset({"gluten", "wheat"}),
    "dairy free": frozenset({"milk"}),
    "halal": frozenset({"pork", "alcohol"}),
    "kosher": frozenset({"pork", "crustacean-shellfish", "mollusc"}),
}


def _normalize(name: str) -> str:
    return " ".join(name.casefold().replace("-", " ").split())


for _tag in ExclusionTag:
    _TAGS_BY_NAME.setdefault(_normalize(_tag.value), frozenset({_tag.value}))
    _TAGS_BY_NAME.setdefault(_normalize(_tag.label), frozenset({_tag.value}))


@dataclass(frozen=True)
class Fix:
    """A suggested fix. `day` is the cook day to add, for `add_cook_day`."""

    code: str
    label: str
    day: Day | None = None


@dataclass(frozen=True, eq=False)
class PlanWarning:
    """One warning on a meal.

    `target_id` is the Meal or TemplateMeal id, or None for a meal that isn't saved yet; `meal` is
    the view meal either way.
    """

    kind: str
    target_id: int | None
    message: str
    fixes: tuple[Fix, ...]
    meal: ViewMeal | None = None
    missing_equipment: tuple[Equipment, ...] = ()
    equipment_context: str = ""


def tags_for(name: str) -> frozenset[str]:
    """The exclusion tags an allergen or diet name rules out; empty if it maps to none."""
    key = _normalize(name)
    return _TAGS_BY_NAME.get(key) or _TAGS_BY_NAME.get(key.removesuffix("s"), frozenset())


def firm_tags(diet: Iterable[dict] | None, allergens: Iterable[dict] | None) -> frozenset[str]:
    """Tags ruled out by a person's or household's stored answers: every allergen, firm diets."""
    names = [entry["name"] for entry in allergens or ()]
    names += [entry["name"] for entry in diet or () if entry.get("firm")]
    return frozenset(tag for name in names for tag in tags_for(name))


def plan_warnings(plan: MealPlan | PlanTemplate | PlanView) -> list[PlanWarning]:
    """Warnings for a dated plan, saved plan, draft, or plan view, in meal order. Saves nothing.

    Each meal's warnings come in the order diet, equipment, fridge life.
    """
    view = plan if isinstance(plan, PlanView) else PlanView.of(plan)
    meals = [meal for meal in view.meals if _checkable(view, meal)]
    graphs = _load_graphs([meal.recipe_version for meal in meals], view.household_id)
    under = _versions_under(graphs)
    found: dict[ViewMeal, list[PlanWarning]] = defaultdict(list)

    if meals:
        household = Household.objects.only("diet", "allergens").get(pk=view.household_id)
        everyone = firm_tags(household.diet, household.allergens)
        tags = _tags_by_version(graphs)
        for meal in meals:
            warning = _diet_warning(view, meal, everyone, under, tags)
            if warning:
                found[meal].append(warning)

        needs = _equipment_by_version(under)
        owned = set(
            OwnedEquipment.objects.filter(household_id=view.household_id).values_list(
                "equipment_id", flat=True
            )
        )
        for meal in meals:
            warning = _equipment_warning(meal, under, needs, owned)
            if warning:
                found[meal].append(warning)

    for meal, warning in _fridge_warnings(view):
        found[meal].append(warning)
    return [warning for meal in view.meals for warning in found.get(meal, ())]


def break_diets(views: list[PlanView]) -> list[bool]:
    """For each view of one household's plans, whether any meal breaks a firm diet or allergen
    rule. Loads the household and recipe graphs once for the whole list (the Saved plans page)."""
    if not views:
        return []
    household_id = views[0].household_id
    meals = [[meal for meal in view.meals if _checkable(view, meal)] for view in views]
    graphs = _load_graphs([meal.recipe_version for each in meals for meal in each], household_id)
    under = _versions_under(graphs)
    tags = _tags_by_version(graphs)
    household = Household.objects.only("diet", "allergens").get(pk=household_id)
    everyone = firm_tags(household.diet, household.allergens)
    return [
        any(_diet_warning(view, meal, everyone, under, tags) for meal in each)
        for view, each in zip(views, meals, strict=True)
    ]


def _checkable(view: PlanView, meal: ViewMeal) -> bool:
    """A meal with another household's or an unfinished recipe is a plan error, not a warning."""
    version = meal.recipe_version
    return version.household_id in (None, view.household_id) and version.sealed


def _load_graphs(versions: list[RecipeVersion], household_id: int) -> list[ComponentGraph]:
    """The graphs under `versions`, in one load when they're all valid.

    A broken graph is a plan error (#16); the other meals are still checked.
    """
    if not versions:
        return []
    try:
        return [load_graph(versions, household_id)]
    except GraphValidationError:
        pass
    graphs = []
    for version in {version.pk: version for version in versions}.values():
        try:
            graphs.append(load_graph([version], household_id))
        except GraphValidationError:
            continue
    return graphs


def _versions_under(graphs: list[ComponentGraph]) -> dict[int, frozenset[int]]:
    """Each version with every component version under it, at any depth."""
    under: dict[int, frozenset[int]] = {}
    for graph in graphs:
        for version_id in graph.order:  # components first
            children = (line.child_id for line in graph.components.get(version_id, ()))
            under[version_id] = frozenset({version_id}).union(*(under[child] for child in children))
    return under


def _tags_by_version(graphs: list[ComponentGraph]) -> dict[int, set[str]]:
    """Each version's direct exclusion tags."""
    tags: dict[int, set[str]] = defaultdict(set)
    for graph in graphs:
        for version_id, lines in graph.ingredients.items():
            for line in lines:
                tags[version_id].update(line.ingredient.exclusion_tags)
    return tags


def _equipment_by_version(under: dict[int, frozenset[int]]) -> dict[int, list[Equipment]]:
    """Each version's direct equipment. Equipment is shared, so naming it is safe."""
    links = RecipeVersion.equipment.through.objects.filter(
        recipeversion_id__in=under.keys()
    ).select_related("equipment")
    needs = defaultdict(list)
    for link in links:
        needs[link.recipeversion_id].append(link.equipment)
    return needs


def _where(meal: ViewMeal) -> str:
    day = meal.day
    label = f"{day:%a %b} {day.day}" if isinstance(day, datetime.date) else f"Day {day + 1}"
    return f"{label} {meal.slot}"


def _join(words: list[str]) -> str:
    if len(words) <= 2:
        return " and ".join(words)
    return f"{', '.join(words[:-1])}, and {words[-1]}"


def _tag_words(tags: Iterable[str]) -> str:
    return _join([ExclusionTag(tag).label.lower() for tag in sorted(tags)])


def _diet_warning(view, meal, everyone, under, tags) -> PlanWarning | None:
    version_id = meal.recipe_version.pk
    if version_id not in under:
        return None
    has = set().union(*(tags.get(v, ()) for v in under[version_id]))
    # Who can't have what: the household first, then each of its own eaters.
    clashes: dict[frozenset[str], list[str]] = defaultdict(list)
    if everyone & has:
        clashes[frozenset(everyone & has)].append("your household")
    for eater in meal.eaters:
        if eater.household_id != view.household_id:
            continue
        hit = (firm_tags(eater.diet, eater.allergens) & has) - everyone
        if hit:
            clashes[frozenset(hit)].append(eater.name)
    if not clashes:
        return None

    title = meal.recipe_version.title
    if len(clashes) == 1:
        [(hit, who)] = clashes.items()
        text = f"{title} has {_tag_words(hit)}, which {_join(who)} can't have."
    else:
        parts = [f"{_join(who)} can't have {_tag_words(hit)}" for hit, who in clashes.items()]
        text = f"{title} has {_tag_words(set().union(*clashes))}. {'; '.join(parts)}."
    return PlanWarning(
        DIET,
        _row_id(meal),
        f"{_where(meal)}: {text}",
        (Fix(EDIT_MEAL, "Edit meal"), Fix(ASK_CALLIE, "Ask Callie")),
        meal,
    )


def _equipment_warning(meal, under, needs, owned) -> PlanWarning | None:
    version_id = meal.recipe_version.pk
    missing = {
        item.pk: item
        for v in under.get(version_id, ())
        for item in needs.get(v, ())
        if item.pk not in owned
    }
    if not missing:
        return None
    items = tuple(sorted(missing.values(), key=lambda item: item.name))
    names = _join([item.name for item in items])
    context = f"{_where(meal)}: {meal.recipe_version.title}"
    return PlanWarning(
        EQUIPMENT,
        _row_id(meal),
        f"{context} needs equipment you don't have: {names}.",
        (Fix(EDIT_MEAL, "Change meal"), Fix(EDIT_EQUIPMENT, "Update equipment")),
        meal,
        items,
        context,
    )


def _days(count: int) -> str:
    return f"{count} day" if count == 1 else f"{count} days"


def _days_between(start: Day, end: Day) -> int:
    gap = end - start
    return gap.days if isinstance(gap, datetime.timedelta) else gap


def _days_before(day: Day, count: int) -> Day:
    return day - datetime.timedelta(days=count) if isinstance(day, datetime.date) else day - count


def _fridge_warnings(view: PlanView) -> list[tuple[ViewMeal, PlanWarning]]:
    batches, _ = compute_batches(view)
    frozen = frozen_meals(batches)
    fed = [
        (allocation.meal, batch)
        for batch in batches
        for allocation in batch.allocations
        if allocation.meal is not None
    ]
    rules = StorageRule.objects.in_bulk({meal.recipe_version.storage_rule_id for meal, _ in fed})
    found = []
    for meal, batch in fed:
        rule = rules[meal.recipe_version.storage_rule_id]
        age = _days_between(batch.cook_day, meal.day)
        title = meal.recipe_version.title
        if meal in frozen:
            if age <= rule.freezer_days:
                continue
            text = (
                f"{title} is eaten {_days(age)} after it's cooked. It's frozen, but it keeps "
                f"{_days(rule.freezer_days)} in the freezer."
            )
        elif age > rule.fridge_days:
            text = (
                f"{title} is eaten {_days(age)} after it's cooked, but it keeps "
                f"{_days(rule.fridge_days)} in the fridge and can't be frozen."
            )
        else:
            continue
        # The earliest cook day that keeps the meal inside its fridge days. It is always after the
        # meal's current cook day, so it is never one the plan already has.
        day = _days_before(meal.day, rule.fridge_days)
        fix = Fix(ADD_COOK_DAY, "Add a cook day", day)
        found.append(
            (meal, PlanWarning(FRIDGE_LIFE, _row_id(meal), f"{_where(meal)}: {text}", (fix,), meal))
        )
    return found


def _row_id(meal: ViewMeal) -> int | None:
    return meal.row.pk if meal.row is not None else None
