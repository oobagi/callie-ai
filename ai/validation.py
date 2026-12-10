"""Full-draft validation (docs/ai.md#generation-pipeline, step 6; docs/data.md#invariants).

`validate_draft` reads a written draft and returns every problem as a `DraftError`. A valid
manifest shape proves nothing (docs/ai.md#failures), so it checks what the draft says:

- **Shape:** the draft spans the requested days, and its cook days fall inside it.
- **Slots:** every meal is on a requested day and slot, and every requested eater gets each
  requested meal every day, and their snacks.
- **Eaters:** every eater is one of the request's.
- **Calculation and graph:** `compute_batches` finds no plan error (cook days, servings, an
  unfinished or foreign recipe) and the component graph is acyclic, depth-bounded, and
  dimensionally consistent.
- **Firm exclusions:** no meal's flattened ingredients (nested components included) break a firm
  exclusion of its eaters or the household, by exclusion tag or matched ingredient. Unreviewed
  ingredients, like the ones Callie makes up for new recipes, are also checked by name, since
  their tags are only a guess.
- **Equipment:** no meal's recipe, or a component under it, needs equipment the request lacks.
- **Size:** at most MAX_RECIPES distinct recipes.

Generation runs it twice: on a trial write that is always rolled back (so a failed check can go
to one repair call outside any transaction), and again inside the final save.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from catalog.models import ExclusionTag, RecipeVersion
from planning.models import MealSlot
from planning.services.batches import PlanView, ViewMeal, compute_batches
from planning.services.graph import ComponentGraph, GraphValidationError, load_graph

if TYPE_CHECKING:
    from planning.models import PlanTemplate

    from .snapshot import FirmExclusion, RequestSnapshot

MAX_RECIPES = 24
MAX_ERRORS = 20

# Error codes. Plan and graph errors from `compute_batches` keep their own codes.
DAYS = "days"
COOK_DAY = "cook_day"
SLOT = "slot"
MISSING_MEAL = "missing_meal"
EATER = "eater"
FIRM_EXCLUSION = "firm_exclusion"
EQUIPMENT = "equipment"
TOO_MANY_RECIPES = "too_many_recipes"

# Words that name a tag in an ingredient's name, beyond the tag itself. Only checked on
# unreviewed ingredients, whose tags are guesses.
TAG_WORDS: dict[str, tuple[str, ...]] = {
    ExclusionTag.MILK: (
        "dairy",
        "cheese",
        "cream",
        "yogurt",
        "ghee",
        "whey",
        "butter",
        "buttermilk",
        "casein",
        "parmesan",
        "mozzarella",
        "cheddar",
        "feta",
        "ricotta",
        "mascarpone",
        "paneer",
    ),
    ExclusionTag.EGG: ("eggs", "mayonnaise", "mayo"),
    ExclusionTag.FISH: ("salmon", "tuna", "cod", "anchovy", "anchovies", "sardine", "tilapia"),
    ExclusionTag.CRUSTACEAN_SHELLFISH: ("shrimp", "prawn", "prawns", "crab", "lobster"),
    ExclusionTag.TREE_NUT: (
        "almond",
        "almonds",
        "cashew",
        "cashews",
        "walnut",
        "walnuts",
        "pecan",
        "pecans",
        "pistachio",
        "pistachios",
        "hazelnut",
        "hazelnuts",
    ),
    ExclusionTag.PEANUT: ("peanuts",),
    ExclusionTag.WHEAT: (
        "flour",
        "bread",
        "breadcrumbs",
        "panko",
        "pasta",
        "couscous",
        "noodles",
        "soy sauce",
    ),
    ExclusionTag.GLUTEN: (
        "flour",
        "bread",
        "breadcrumbs",
        "panko",
        "pasta",
        "couscous",
        "barley",
        "rye",
        "seitan",
        "soy sauce",
    ),
    ExclusionTag.SOY: ("tofu", "tempeh", "edamame", "miso", "soybean", "soybeans"),
    ExclusionTag.SESAME: ("tahini",),
    ExclusionTag.MOLLUSC: ("clam", "clams", "mussel", "mussels", "oyster", "oysters", "squid"),
    ExclusionTag.MEAT: ("chicken", "turkey", "beef", "pork", "lamb", "bacon", "ham", "sausage"),
    ExclusionTag.PORK: ("bacon", "ham", "prosciutto", "pancetta", "chorizo"),
    ExclusionTag.BEEF: ("steak", "brisket"),
    ExclusionTag.POULTRY: ("chicken", "turkey", "duck"),
    ExclusionTag.ALCOHOL: ("wine", "beer", "rum", "vodka", "sake", "mirin", "bourbon"),
    ExclusionTag.ANIMAL_PRODUCT: ("honey", "gelatin", "lard"),
}

# Plant foods named like dairy ("coconut milk", "peanut butter"): the dairy word is dropped and
# the plant word kept, so "almond milk" still names a tree nut.
PLANT_DAIRY = re.compile(
    r"\b(coconut|oat|almond|soy|rice|cashew|peanut|nut|seed|cocoa|shea) "
    r"(?:milk|butter|cream|yogurt)\b"
)
# "Dairy-free yogurt" says it has no dairy.
FREE_OF = re.compile(r"\b([a-z]+) free\b")
# "Vegan cheese" says it has no animal products.
ANIMAL_TAGS = frozenset(
    {
        ExclusionTag.MILK,
        ExclusionTag.EGG,
        ExclusionTag.FISH,
        ExclusionTag.CRUSTACEAN_SHELLFISH,
        ExclusionTag.MOLLUSC,
        ExclusionTag.MEAT,
        ExclusionTag.PORK,
        ExclusionTag.BEEF,
        ExclusionTag.POULTRY,
        ExclusionTag.ANIMAL_PRODUCT,
    }
)


@dataclass(frozen=True)
class DraftError:
    """One problem with a draft. `code` is machine-readable; `target` names what's wrong (such
    as "meal:3:dinner:0", "recipe:42", or "draft"); `message` is for people."""

    code: str
    target: str
    message: str


def validate_draft(draft: PlanTemplate, snapshot: RequestSnapshot) -> list[DraftError]:
    """Every problem with a written draft, at most MAX_ERRORS. Empty means it passes."""
    view = PlanView.from_template(draft)
    errors = _shape_errors(draft, snapshot)
    errors += _slot_errors(view, snapshot)
    errors += _plan_errors(view)
    meals = [meal for meal in view.meals if _checkable(view, meal)]
    graphs = _load_graphs([meal.recipe_version for meal in meals], view.household_id)
    under = _versions_under(graphs)
    errors += _exclusion_errors(meals, snapshot, graphs, under)
    errors += _equipment_errors(meals, snapshot, under)
    versions = {meal.recipe_version.recipe_id for meal in view.meals}
    if len(versions) > MAX_RECIPES:
        errors.append(
            DraftError(
                TOO_MANY_RECIPES,
                "draft",
                f"The plan uses {len(versions)} recipes; the limit is {MAX_RECIPES}.",
            )
        )
    return _unique(errors)[:MAX_ERRORS]


def _unique(errors: list[DraftError]) -> list[DraftError]:
    return list(dict.fromkeys(errors))


def meal_target(meal: ViewMeal) -> str:
    return f"meal:{meal.day}:{meal.slot}:{meal.slot_index}"


def _where(day: int, slot: str) -> str:
    return f"Day {day + 1} {slot}"


def _meal_where(meal: ViewMeal) -> str:
    return _where(meal.day, meal.slot)


# Shape, slots, and eaters


def _shape_errors(draft: PlanTemplate, snapshot: RequestSnapshot) -> list[DraftError]:
    days = snapshot.coverage.days
    errors = []
    if draft.days != days:
        errors.append(
            DraftError(DAYS, "draft", f"The plan has {draft.days} days, but {days} were asked for.")
        )
    for day in sorted(set(draft.cook_days)):
        if day >= days:
            errors.append(
                DraftError(COOK_DAY, f"cook_day:{day}", f"Cook day {day + 1} is outside the plan.")
            )
    return errors


def _slot_errors(view: PlanView, snapshot: RequestSnapshot) -> list[DraftError]:
    coverage = snapshot.coverage
    requested = set(coverage.meals)
    members = {member.id: member.name for member in snapshot.members}
    errors = []
    # (day, slot) -> member id -> meals they get there
    fed: dict[tuple[int, str], dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for meal in view.meals:
        where = _meal_where(meal)
        if meal.day >= coverage.days:
            errors.append(DraftError(SLOT, meal_target(meal), f"{where} is outside the plan."))
            continue
        if meal.slot not in requested:
            errors.append(DraftError(SLOT, meal_target(meal), f"{where} wasn't asked for."))
            continue
        for eater in meal.eaters:
            if eater.pk not in members:
                errors.append(
                    DraftError(
                        EATER,
                        meal_target(meal),
                        f"{where} has an eater who isn't in this request.",
                    )
                )
            else:
                fed[(meal.day, meal.slot)][eater.pk] += 1

    for day in range(coverage.days):
        for slot in coverage.meals:
            wanted = coverage.snacks_per_day if slot == MealSlot.SNACK else 1
            for member_id, name in members.items():
                got = fed[(day, slot)][member_id]
                if got >= wanted:
                    continue
                what = (
                    f"{wanted - got} more snack{'s' if wanted - got > 1 else ''}"
                    if slot == MealSlot.SNACK
                    else "a meal"
                )
                errors.append(
                    DraftError(
                        MISSING_MEAL,
                        f"slot:{day}:{slot}:member:{member_id}",
                        f"{_where(day, slot)}: {name} needs {what}.",
                    )
                )
    return errors


def _plan_errors(view: PlanView) -> list[DraftError]:
    """Calculation and component-graph errors, which keep their codes."""
    _, problems = compute_batches(view)
    errors = []
    for problem in problems:
        if problem.meal is not None:
            target = meal_target(problem.meal)
        elif problem.version_id is not None:
            target = f"version:{problem.version_id}"
        else:
            target = "draft"
        errors.append(DraftError(problem.code, target, problem.message))
    return errors


# Firm exclusions and equipment


def _checkable(view: PlanView, meal: ViewMeal) -> bool:
    """Meals with another household's or an unfinished recipe are plan errors already."""
    version = meal.recipe_version
    return version.household_id in (None, view.household_id) and version.sealed


def _load_graphs(versions: list[RecipeVersion], household_id: int) -> list[ComponentGraph]:
    """The graphs under `versions`: one load when they're all valid, else one per valid version.
    A broken graph is reported by `_plan_errors`."""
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


def _applies(entry: FirmExclusion, meal: ViewMeal) -> bool:
    """A household-wide entry applies to every meal; a member's only to meals they eat."""
    return not entry.members or any(eater.pk in entry.members for eater in meal.eaters)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _has_word(name: str, word: str) -> bool:
    return re.search(rf"\b{re.escape(_words(word))}\b", name) is not None


def _name_forms(name: str) -> list[str]:
    """An entry name without a leading "no", and singular forms ("Peanuts" -> "peanut")."""
    key = _words(name)
    for prefix in ("no ", "non ", "without "):
        key = key.removeprefix(prefix)
    forms = [key]
    if key.endswith("es"):
        forms.append(key[:-2])
    if key.endswith("s"):
        forms.append(key[:-1])
    return [form for form in forms if form]


def _named(entry: FirmExclusion, ingredient_name: str) -> bool:
    """Whether an ingredient's name suggests it breaks `entry`: the entry's own name (not a
    diet's: "vegetarian chili" is fine for a vegetarian), its tags, and words for them. A name
    that says it's free of one of those ("peanut-free", "vegan") doesn't count."""
    name = PLANT_DAIRY.sub(r"\1", _words(ingredient_name))
    tags = set(entry.tags)
    if _has_word(name, "vegan"):
        tags -= ANIMAL_TAGS
    words = [] if entry.kind == "diet" else _name_forms(entry.name)
    for tag in sorted(tags):
        words += [_words(tag), _words(ExclusionTag(tag).label), *TAG_WORDS.get(tag, ())]
    free = set(FREE_OF.findall(name))
    if free & {word for phrase in words for word in phrase.split()}:
        return False
    return any(_has_word(name, word) for word in words)


def _guessed(ingredient) -> bool:
    """A household-only ingredient nobody reviewed, like one Callie made up for a new recipe.
    Its tags are a guess, so its name is checked too."""
    return ingredient.owner_id is not None and not ingredient.reviewed


def _exclusion_errors(
    meals: list[ViewMeal],
    snapshot: RequestSnapshot,
    graphs: list[ComponentGraph],
    under: dict[int, frozenset[int]],
) -> list[DraftError]:
    entries = snapshot.firm_exclusions
    if not entries:
        return []
    lines = {version_id: rows for graph in graphs for version_id, rows in graph.ingredients.items()}
    errors = []
    for meal in meals:
        versions = under.get(meal.recipe_version.pk)
        if versions is None:
            continue
        ingredients = {line.ingredient for v in versions for line in lines.get(v, ())}
        for entry in entries:
            if not _applies(entry, meal):
                continue
            hits = sorted(
                {
                    ingredient.name
                    for ingredient in ingredients
                    if set(entry.tags) & set(ingredient.exclusion_tags)
                    or ingredient.pk in entry.ingredient_ids
                    or (_guessed(ingredient) and _named(entry, ingredient.name))
                }
            )
            if not hits:
                continue
            who = _who(entry, meal, snapshot)
            errors.append(
                DraftError(
                    FIRM_EXCLUSION,
                    meal_target(meal),
                    f"{_meal_where(meal)}: {meal.recipe_version.title} has {', '.join(hits)}, "
                    f"which breaks {who} {entry.name} exclusion.",
                )
            )
    return errors


def _who(entry: FirmExclusion, meal: ViewMeal, snapshot: RequestSnapshot) -> str:
    if not entry.members:
        return "the household's"
    names = {member.id: member.name for member in snapshot.members}
    eating = [names[e.pk] for e in meal.eaters if e.pk in entry.members and e.pk in names]
    return f"{' and '.join(eating)}'s" if eating else "an eater's"


def _equipment_errors(
    meals: list[ViewMeal], snapshot: RequestSnapshot, under: dict[int, frozenset[int]]
) -> list[DraftError]:
    if not meals:
        return []
    needs: dict[int, dict[int, str]] = defaultdict(dict)
    links = RecipeVersion.equipment.through.objects.filter(
        recipeversion_id__in=set().union(*under.values()) if under else ()
    ).values_list("recipeversion_id", "equipment_id", "equipment__name")
    for version_id, equipment_id, name in links:
        needs[version_id][equipment_id] = name
    owned = snapshot.equipment_ids
    errors = []
    for meal in meals:
        missing = {
            equipment_id: name
            for v in under.get(meal.recipe_version.pk, ())
            for equipment_id, name in needs[v].items()
            if equipment_id not in owned
        }
        if missing:
            names = ", ".join(sorted(missing.values()))
            errors.append(
                DraftError(
                    EQUIPMENT,
                    meal_target(meal),
                    f"{_meal_where(meal)}: {meal.recipe_version.title} needs {names}, which "
                    "the household doesn't have.",
                )
            )
    return errors
