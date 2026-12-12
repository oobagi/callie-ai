"""Component graph (#15): validation, flattening, and the topological-order helper."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model

from accounts.models import Household
from catalog.models import (
    Ingredient,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeVersion,
    StorageRule,
    hash_content,
)
from planning.services.graph import (
    AMOUNT,
    CYCLE,
    DIMENSION,
    MAX_DEPTH,
    NOT_COMPONENT,
    TOO_DEEP,
    UNAVAILABLE,
    UNKNOWN_COMPONENT,
    UNSEALED,
    ComponentLine,
    CycleError,
    GraphValidationError,
    exclusion_tags,
    flatten,
    load_graph,
    topological_order,
    validate_graph,
)
from planning.services.quantities import Quantity

pytestmark = pytest.mark.django_db


def household(name):
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    return Household.objects.create(owner=user, name=name)


def ingredient(slug, dimension="mass", tags=()):
    return Ingredient.objects.create(
        slug=slug,
        name=slug,
        category="other",
        unit_dimension=dimension,
        exclusion_tags=list(tags),
    )


def version(slug, kind="component", yield_amount="1000", yield_unit="g", owner=None):
    recipe = Recipe.objects.create(slug=slug, kind=kind, provenance_source="original", owner=owner)
    rule = StorageRule.objects.create(slug=f"rule-{slug}", food_type=slug, fridge_days=3)
    return RecipeVersion.objects.create(
        recipe=recipe,
        household=owner,
        number=1,
        title=slug,
        yield_amount=Decimal(yield_amount),
        yield_unit=yield_unit,
        serving_amount=Decimal("100") if kind == "component" else None,
        storage_rule=rule,
        content_hash=hash_content(slug),
    )


def dish(slug, servings="2"):
    return version(slug, kind="dish", yield_amount=servings, yield_unit="count")


def uses(parent, ingredient, amount, unit=None):
    unit = unit or {"mass": "g", "volume": "mL", "count": "count"}[ingredient.unit_dimension]
    RecipeIngredient.objects.create(
        version=parent, ingredient=ingredient, amount=Decimal(amount), unit=unit
    )


def needs(parent, child, amount, unit=None):
    RecipeComponent.objects.create(
        parent=parent, child=child, amount=Decimal(amount), unit=unit or child.yield_unit
    )


def seal_all(*unsealed):
    """Seal every built version, as a real saved recipe is, except the ones still being drafted."""
    skip = [v.pk for v in unsealed]
    for v in RecipeVersion.objects.filter(sealed=False).exclude(pk__in=skip):
        v.seal()


def codes(errors):
    return [error.code for error in errors]


# Topological order


def test_topological_order_puts_dependencies_first():
    order = topological_order({"bowl": ["rice", "sauce"], "sauce": ["chili-oil"]})
    assert set(order) == {"bowl", "rice", "sauce", "chili-oil"}
    assert order.index("chili-oil") < order.index("sauce") < order.index("bowl")
    assert order.index("rice") < order.index("bowl")


def test_topological_order_reports_the_cycle():
    with pytest.raises(CycleError) as caught:
        topological_order({"a": ["b"], "b": ["c"], "c": ["a"]})
    cycle = caught.value.cycle
    assert cycle[0] == cycle[-1]
    assert set(cycle) == {"a", "b", "c"}


# Flattening


def test_flatten_scales_components_by_amount_over_child_yield():
    # The recipes.md example: 2 servings need 300 g of a rice component that makes 1,000 g from
    # 330 g raw rice, so one batch counts 99 g raw rice (49.5 g per serving).
    raw_rice, water, egg = (
        ingredient("rice"),
        ingredient("water", "volume"),
        ingredient("egg", "count"),
    )
    rice = version("steamed-white-rice")
    uses(rice, raw_rice, "330")
    uses(rice, water, "500")
    bowl = dish("rice-bowl-with-egg")
    uses(bowl, egg, "2")
    needs(bowl, rice, "300")

    seal_all()
    assert validate_graph(bowl) == []
    assert flatten(bowl) == {
        raw_rice: Quantity(Decimal("99"), "mass"),
        water: Quantity(Decimal("150"), "volume"),
        egg: Quantity(Decimal("2"), "count"),
    }


def test_flatten_finds_nested_sauce_ingredients_and_their_exclusions():
    peanut = ingredient("peanut-butter", tags=["peanut"])
    sesame = ingredient("sesame-oil", "volume", tags=["sesame"])
    tofu = ingredient("tofu", tags=["soy"])
    chili_oil = version("chili-oil", yield_amount="200", yield_unit="mL")
    uses(chili_oil, sesame, "200")
    sauce = version("peanut-sauce", yield_amount="400", yield_unit="mL")
    uses(sauce, peanut, "200")
    needs(sauce, chili_oil, "40")
    bowl = dish("tofu-bowl")
    uses(bowl, tofu, "300")
    needs(bowl, sauce, "100")

    seal_all()
    flat = flatten(bowl)
    assert flat[peanut] == Quantity(Decimal("50"), "mass")
    assert flat[sesame] == Quantity(Decimal("10"), "volume")  # 100/400 of 40/200 of 200 mL
    assert exclusion_tags(bowl) == {"peanut", "sesame", "soy"}


def test_flatten_adds_an_ingredient_reached_by_two_paths():
    garlic = ingredient("garlic")
    rice = version("garlic-rice")
    uses(rice, garlic, "10")
    sauce = version("garlic-sauce", yield_amount="100", yield_unit="mL")
    uses(sauce, garlic, "20")
    needs(sauce, rice, "500")  # half the rice batch: 5 g garlic
    bowl = dish("garlic-bowl")
    uses(bowl, garlic, "1")
    needs(bowl, rice, "1000")  # 10 g
    needs(bowl, sauce, "50")  # half the sauce: 10 g + 2.5 g

    seal_all()
    assert flatten(bowl) == {garlic: Quantity(Decimal("23.5"), "mass")}


def test_flatten_of_a_recipe_with_no_lines_is_empty():
    plain = dish("plain")
    seal_all()
    assert flatten(plain) == {}


def test_flatten_refuses_an_invalid_graph():
    a, b = version("a"), version("b")
    needs(a, b, "10")
    needs(b, a, "10")
    seal_all()
    with pytest.raises(GraphValidationError) as caught:
        flatten(a)
    assert codes(caught.value.errors) == [CYCLE]


# Validation


def test_cycles_are_rejected():
    a, b, c = version("a"), version("b"), version("c")
    needs(a, b, "10")
    needs(b, c, "10")
    needs(c, a, "10")
    bowl = dish("bowl")
    needs(bowl, a, "10")

    seal_all()
    errors = validate_graph(bowl)
    assert codes(errors) == [CYCLE]
    assert "Components loop" in errors[0].message


def _chain(levels):
    """A dish over `levels` nested components."""
    parent = top = dish("top")
    for i in range(levels):
        child = version(f"level-{i + 1}")
        needs(parent, child, "10")
        parent = child
    return top


def test_depth_of_four_is_allowed():
    top = _chain(MAX_DEPTH)
    seal_all()
    assert validate_graph(top) == []


def test_depth_over_four_is_rejected():
    top = _chain(MAX_DEPTH + 1)
    seal_all()
    errors = validate_graph(top)
    assert codes(errors) == [TOO_DEEP]
    assert "5 levels" in errors[0].message


def test_unknown_component_ids_are_rejected():
    rice = version("rice")
    bowl = dish("bowl")
    seal_all(bowl)
    errors = validate_graph(
        bowl,
        [
            ComponentLine(child_id=rice.pk, amount=Decimal("300"), unit="g"),
            ComponentLine(child_id=999_999, amount=Decimal("300"), unit="g"),
        ],
    )
    assert codes(errors) == [UNKNOWN_COMPONENT]
    assert errors[0].target_id == 999_999


def test_another_households_component_counts_as_unknown():
    theirs = version("their-rice", owner=household("them"))
    mine = household("us")
    bowl = RecipeVersion(recipe=Recipe(slug="bowl", kind="dish"), household=mine, title="bowl")
    seal_all()
    errors = validate_graph(bowl, [ComponentLine(theirs.pk, Decimal("10"), "g")])
    assert codes(errors) == [UNKNOWN_COMPONENT]


def test_unsaved_lines_that_close_a_loop_are_rejected():
    rice, sauce = version("rice"), version("sauce", yield_unit="mL")
    needs(rice, sauce, "10")
    seal_all(sauce)
    errors = validate_graph(sauce, [ComponentLine(rice.pk, Decimal("10"), "g")])
    assert codes(errors) == [CYCLE]


def test_child_amount_must_use_the_childs_yield_dimension():
    sauce = version("sauce", yield_amount="400", yield_unit="mL")
    bowl = dish("bowl")
    needs(bowl, sauce, "100", unit="g")
    seal_all()
    errors = validate_graph(bowl)
    assert codes(errors) == [DIMENSION]
    assert errors[0].version_id == bowl.pk
    assert errors[0].target_id == sauce.pk


def test_nested_dimension_mismatches_are_found():
    oil = ingredient("oil", "volume")
    sauce = version("sauce", yield_unit="mL")
    uses(sauce, oil, "50", unit="g")
    bowl = dish("bowl")
    needs(bowl, sauce, "100")
    seal_all()
    errors = validate_graph(bowl)
    assert codes(errors) == [DIMENSION]
    assert errors[0].version_id == sauce.pk


def test_only_components_can_be_children():
    soup = dish("soup")
    bowl = dish("bowl")
    seal_all(bowl)
    errors = validate_graph(bowl, [ComponentLine(soup.pk, Decimal("1"), "count")])
    assert codes(errors) == [NOT_COMPONENT]


def test_unsaved_amounts_must_be_positive():
    rice = version("rice")
    seal_all()
    errors = validate_graph(dish("bowl"), [ComponentLine(rice.pk, Decimal("0"), "g")])
    assert codes(errors) == [AMOUNT]


def test_a_hidden_version_reveals_nothing_about_its_contents():
    them = household("them")
    secret_oil = Ingredient.objects.create(
        slug="secret-oil", name="secret-oil", category="other", unit_dimension="volume", owner=them
    )
    inner = version("their-inner-paste", owner=them)
    theirs = version("their-secret-sauce", yield_unit="mL", owner=them)
    uses(theirs, secret_oil, "50", unit="g")  # a bad line of their own
    needs(theirs, inner, "10")
    needs(theirs, version("missing-later"), "10")
    bowl = dish("bowl")
    seal_all(bowl)

    errors = validate_graph(bowl, [ComponentLine(theirs.pk, Decimal("10"), "mL")])
    assert codes(errors) == [UNKNOWN_COMPONENT]
    assert errors[0].target_id == theirs.pk
    text = " ".join(e.message for e in errors)
    for name in ("their-secret-sauce", "secret-oil", "their-inner-paste", "missing-later"):
        assert name not in text
    assert {e.target_id for e in errors} | {e.version_id for e in errors} <= {theirs.pk, bowl.pk}


def test_unsealed_children_are_rejected():
    oil = ingredient("oil", "volume")
    draft = version("draft-sauce", yield_unit="mL")
    uses(draft, oil, "50", unit="g")
    bowl = dish("bowl")
    needs(bowl, draft, "10")
    bowl.seal()

    errors = validate_graph(bowl)
    assert codes(errors) == [UNSEALED]
    assert errors[0].target_id == draft.pk
    with pytest.raises(GraphValidationError):
        flatten(bowl)


# Loading several roots at once


def fresh(*versions):
    """Reread versions that `seal_all` sealed in the database."""
    for v in versions:
        v.refresh_from_db()


def test_load_graph_orders_shared_components_before_every_root(django_assert_max_num_queries):
    rice, sauce = version("rice"), version("sauce", yield_unit="mL")
    uses(rice, ingredient("raw-rice"), "330")
    bowl, plate = dish("bowl"), dish("plate")
    needs(bowl, rice, "300")
    needs(bowl, sauce, "30")
    needs(plate, rice, "200")
    seal_all()
    fresh(bowl, plate)

    with django_assert_max_num_queries(4):
        graph = load_graph([bowl, plate, bowl], household_id=None)
    order = graph.order
    assert set(order) == {rice.pk, sauce.pk, bowl.pk, plate.pk}
    assert order.index(rice.pk) < min(order.index(bowl.pk), order.index(plate.pk))
    assert [line.child_id for line in graph.components[bowl.pk]] == [rice.pk, sauce.pk]
    assert [line.ingredient.slug for line in graph.ingredients[rice.pk]] == ["raw-rice"]
    assert sauce.pk not in graph.ingredients


def test_load_graph_checks_each_roots_depth():
    deep, shallow = _chain(MAX_DEPTH + 1), dish("shallow")
    seal_all()
    fresh(deep, shallow)
    with pytest.raises(GraphValidationError) as caught:
        load_graph([shallow, deep], household_id=None)
    assert [(e.code, e.version_id) for e in caught.value.errors] == [(TOO_DEEP, deep.pk)]


def test_load_graph_reports_roots_it_cannot_plan_with():
    other = household("other")
    secret = version("secret", kind="dish", yield_amount="2", yield_unit="count", owner=other)
    draft, plate = dish("draft"), dish("plate")
    seal_all(draft)
    fresh(secret, plate)
    with pytest.raises(GraphValidationError) as caught:
        load_graph([secret, draft, plate], household_id=None)
    errors = caught.value.errors
    assert [(e.code, e.version_id) for e in errors] == [(UNAVAILABLE, None), (UNSEALED, draft.pk)]
    assert "secret" not in errors[0].message
