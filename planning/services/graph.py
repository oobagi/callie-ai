"""The component graph: validation, flattening, and a shared topological order.

A recipe version can need component versions, which can need their own (docs/data.md#components).
The graph must be acyclic, nest at most `MAX_DEPTH` component levels below the recipe, and be
dimensionally consistent: a component line uses its child's yield unit, and an ingredient line
uses its ingredient's unit.

Scaling (docs/recipes.md#seed-format): every line is for one batch of its recipe's stated yield.
A component line's amount is in the child's yield unit, so the child's lines scale by
amount / child yield.
"""

from __future__ import annotations

import graphlib
from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from catalog.models import (
    UNIT_FOR_DIMENSION,
    Ingredient,
    RecipeComponent,
    RecipeIngredient,
    RecipeKind,
    RecipeVersion,
)
from planning.services.quantities import Quantity

MAX_DEPTH = 4

# GraphError codes.
CYCLE = "cycle"
TOO_DEEP = "too_deep"
UNKNOWN_COMPONENT = "unknown_component"
NOT_COMPONENT = "not_component"
DIMENSION = "dimension"
AMOUNT = "amount"
UNSEALED = "unsealed"
UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class GraphError:
    """One problem in a component graph.

    `version_id` is the recipe version whose line is wrong (None for an unsaved version), and
    `target_id` the component version or ingredient that line points at, when there is one.
    """

    code: str
    message: str
    version_id: int | None = None
    target_id: int | None = None


class CycleError(ValueError):
    """The dependencies loop. `cycle` lists the nodes, starting and ending on the same one."""

    def __init__(self, cycle: list):
        self.cycle = cycle
        super().__init__(f"Dependency cycle: {' -> '.join(map(str, cycle))}")


class GraphValidationError(ValueError):
    """Raised by `flatten` when the graph has errors. `errors` lists them."""

    def __init__(self, errors: list[GraphError]):
        self.errors = errors
        super().__init__("; ".join(error.message for error in errors))


def topological_order[K: Hashable](dependencies: Mapping[K, Iterable[K]]) -> list[K]:
    """Order nodes so each comes after everything it depends on.

    `dependencies` maps each node to the nodes it needs. Nodes that only appear as dependencies
    are included. Wraps stdlib `graphlib.TopologicalSorter`; raises `CycleError` on a loop.
    """
    sorter = graphlib.TopologicalSorter(dependencies)
    try:
        return list(sorter.static_order())
    except graphlib.CycleError as exc:
        raise CycleError(list(exc.args[1])) from exc


@dataclass(frozen=True)
class ComponentLine:
    """An unsaved component line, for checking a recipe before it is written."""

    child_id: int
    amount: Decimal
    unit: str


class _Root:
    """Graph key for an unsaved root version."""

    def __repr__(self) -> str:
        return "new recipe"


@dataclass
class _Graph:
    roots: tuple[Hashable, ...]
    household_id: int | None
    versions: dict[Hashable, RecipeVersion] = field(default_factory=dict)
    components: dict[Hashable, list[ComponentLine]] = field(
        default_factory=lambda: defaultdict(list)
    )
    ingredients: dict[Hashable, list[RecipeIngredient]] = field(
        default_factory=lambda: defaultdict(list)
    )

    @property
    def root(self) -> Hashable:
        """The one root, for single-version callers."""
        return self.roots[0]

    def id_of(self, key: Hashable) -> int | None:
        return None if isinstance(key, _Root) else key

    def title(self, key: Hashable) -> str:
        version = self.versions.get(key)
        return version.title if version is not None else repr(key)


def _load(
    roots: Sequence[RecipeVersion],
    household_id: int | None,
    pending: Iterable[ComponentLine] | None = None,
) -> _Graph:
    """Read the roots' graph with a few queries per level, stopping at loops.

    Only versions `household_id` can see are loaded, and only sealed ones are walked into, so
    nothing about another household's recipes can reach an error message. `pending` replaces the
    lines of a single root.
    """
    keys = tuple(v.pk if v.pk is not None else _Root() for v in roots)
    graph = _Graph(roots=keys, household_id=household_id)
    graph.versions.update(zip(keys, roots, strict=True))
    explored = set(keys)
    visible = RecipeVersion.objects.visible_to(graph.household_id).select_related("recipe")

    def reach(child_ids: set) -> set:
        """Load the visible children not seen yet; return the sealed ones to walk into."""
        new = child_ids - graph.versions.keys()
        graph.versions.update(visible.in_bulk(new))
        return {
            key for key in child_ids - explored if key in graph.versions and _walkable(graph, key)
        }

    if pending is not None:
        lines = list(pending)
        graph.components[graph.root] = lines
        frontier = reach({line.child_id for line in lines})
    else:
        frontier = set(keys)

    while frontier:
        explored |= frontier
        rows = RecipeComponent.objects.filter(parent_id__in=frontier)
        child_ids = set()
        for row in rows:
            graph.components[row.parent_id].append(
                ComponentLine(child_id=row.child_id, amount=row.amount, unit=row.unit)
            )
            child_ids.add(row.child_id)
        frontier = reach(child_ids)

    saved = [key for key in explored if not isinstance(key, _Root)]
    for line in RecipeIngredient.objects.filter(version_id__in=saved).select_related("ingredient"):
        graph.ingredients[line.version_id].append(line)
    return graph


def _walkable(graph: _Graph, key: Hashable) -> bool:
    """A root is always walked; a child only once it is sealed."""
    return key in graph.roots or graph.versions[key].sealed


def _check_lines(graph: _Graph) -> tuple[list[GraphError], dict[Hashable, list[Hashable]]]:
    """Check each line and return the edges between known versions."""
    errors: list[GraphError] = []
    edges: dict[Hashable, list[Hashable]] = {key: [] for key in graph.versions}

    for parent, lines in graph.components.items():
        parent_id = graph.id_of(parent)
        for line in lines:
            child = graph.versions.get(line.child_id)
            if child is None:
                errors.append(
                    GraphError(
                        UNKNOWN_COMPONENT,
                        f"{graph.title(parent)} uses component {line.child_id}, which doesn't "
                        "exist or isn't available.",
                        parent_id,
                        line.child_id,
                    )
                )
                continue
            edges[parent].append(line.child_id)
            if not _walkable(graph, line.child_id):
                errors.append(
                    GraphError(
                        UNSEALED,
                        f"{graph.title(parent)} uses {child.title}, which isn't finished yet.",
                        parent_id,
                        child.pk,
                    )
                )
            elif child.recipe.kind != RecipeKind.COMPONENT:
                errors.append(
                    GraphError(
                        NOT_COMPONENT,
                        f"{graph.title(parent)} uses {child.title}, which isn't a component.",
                        parent_id,
                        child.pk,
                    )
                )
            elif line.unit != child.yield_unit:
                errors.append(
                    GraphError(
                        DIMENSION,
                        f"{graph.title(parent)} needs {child.title} in {line.unit}, but it "
                        f"yields {child.yield_unit}.",
                        parent_id,
                        child.pk,
                    )
                )
            if Decimal(line.amount) <= 0:
                errors.append(
                    GraphError(
                        AMOUNT,
                        f"{graph.title(parent)} needs a positive amount of {child.title}.",
                        parent_id,
                        child.pk,
                    )
                )

    for key, lines in graph.ingredients.items():
        for line in lines:
            expected = UNIT_FOR_DIMENSION[line.ingredient.unit_dimension]
            if line.unit != expected:
                errors.append(
                    GraphError(
                        DIMENSION,
                        f"{graph.title(key)} measures {line.ingredient.name} in {line.unit}, "
                        f"but it's measured in {expected}.",
                        key,
                        line.ingredient_id,
                    )
                )
    return errors, edges


def _depths(edges: Mapping[Hashable, list[Hashable]], order: list) -> dict[Hashable, int]:
    """Component levels below each node on its longest path. `order` lists children first."""
    depth: dict[Hashable, int] = {}
    for key in order:
        depth[key] = 1 + max((depth[child] for child in edges.get(key, ())), default=-1)
    return depth


def _validate(graph: _Graph) -> tuple[list[GraphError], list | None]:
    errors, edges = _check_lines(graph)
    try:
        order = topological_order(edges)
    except CycleError as exc:
        names = " -> ".join(graph.title(key) for key in exc.cycle)
        errors.append(GraphError(CYCLE, f"Components loop: {names}.", graph.id_of(exc.cycle[0])))
        return errors, None
    depths = _depths(edges, order)
    for root in graph.roots:
        if depths[root] > MAX_DEPTH:
            errors.append(
                GraphError(
                    TOO_DEEP,
                    f"{graph.title(root)} nests components {depths[root]} levels deep; the "
                    f"limit is {MAX_DEPTH}.",
                    graph.id_of(root),
                )
            )
    return errors, order


def validate_graph(
    version: RecipeVersion, components: Iterable[ComponentLine] | None = None
) -> list[GraphError]:
    """Check the version's component graph. An empty list means it's valid.

    Catches cycles, nesting deeper than `MAX_DEPTH`, component IDs that don't exist or belong to
    another household, children that aren't sealed yet or aren't components, and lines in the
    wrong unit. Pass
    `components` to check unsaved lines in place of the version's saved ones; the version itself
    may be unsaved then.
    """
    errors, _ = _validate(_load([version], version.household_id, components))
    return errors


def _add(totals: dict[Ingredient, Quantity], ingredient: Ingredient, quantity: Quantity) -> None:
    current = totals.get(ingredient)
    totals[ingredient] = quantity if current is None else current + quantity


def flatten(version: RecipeVersion) -> dict[Ingredient, Quantity]:
    """Raw ingredient amounts for one batch of the version's stated yield.

    Includes ingredients from nested components and sauces at every level, scaled by each
    component line's amount / child yield. Raises `GraphValidationError` if the graph is invalid.
    """
    graph = _load([version], version.household_id)
    errors, order = _validate(graph)
    if errors:
        raise GraphValidationError(errors)

    per_batch: dict[Hashable, dict[Ingredient, Quantity]] = {}
    for key in order:
        totals: dict[Ingredient, Quantity] = {}
        for line in graph.ingredients.get(key, ()):
            _add(totals, line.ingredient, Quantity(line.amount, line.ingredient.unit_dimension))
        for line in graph.components.get(key, ()):
            child = graph.versions[line.child_id]
            factor = Decimal(line.amount) / child.yield_amount
            for ingredient, quantity in per_batch[line.child_id].items():
                _add(totals, ingredient, quantity * factor)
        per_batch[key] = totals
    return per_batch[graph.root]


def exclusion_tags(version: RecipeVersion) -> set[str]:
    """Every exclusion tag on the version's flattened ingredients, nested ones included."""
    return {tag for ingredient in flatten(version) for tag in ingredient.exclusion_tags}


@dataclass(frozen=True)
class ComponentGraph:
    """The component graph under a set of recipe versions, loaded once.

    Maps are keyed by version id. `components` and `ingredients` hold each version's direct lines
    for one batch of its stated yield (a version with none is missing, so use `.get`). `order`
    lists every version with components before the versions that need them.
    """

    versions: Mapping[int, RecipeVersion]
    components: Mapping[int, list[ComponentLine]]
    ingredients: Mapping[int, list[RecipeIngredient]]
    order: list[int]


def load_graph(versions: Iterable[RecipeVersion], household_id: int | None) -> ComponentGraph:
    """Load and check the graph under `versions` as `household_id` sees it, in a few queries.

    Each version must be saved, sealed, and visible to the household; one that isn't is reported
    and not walked. Raises `GraphValidationError` if any part of the graph is invalid.
    """
    errors: list[GraphError] = []
    roots = []
    for version in {version.pk: version for version in versions}.values():
        if version.household_id not in (None, household_id):
            # Name nothing that belongs to another household.
            errors.append(GraphError(UNAVAILABLE, "A recipe isn't available to this household."))
        elif not version.sealed:
            errors.append(GraphError(UNSEALED, f"{version.title} isn't finished yet.", version.pk))
        else:
            roots.append(version)
    graph = _load(roots, household_id)
    graph_errors, order = _validate(graph)
    errors += graph_errors
    if errors:
        raise GraphValidationError(errors)
    return ComponentGraph(
        versions=graph.versions,
        components=dict(graph.components),
        ingredients=dict(graph.ingredients),
        order=order,
    )
