"""Recipe shortlist (#28): compatible recipes only, checked in Python on flattened ingredients."""

import shutil
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from accounts.models import HouseholdMember
from ai.requests import PlanRequest
from ai.shortlist import (
    BREAKFAST_SLOTS,
    COMPONENT_SLOTS,
    MAX_SUMMARIES,
    RecipeSummary,
    current_versions,
    shortlist,
)
from ai.snapshot import build_snapshot
from catalog.models import (
    Equipment,
    FavoriteRecipe,
    Ingredient,
    OwnedEquipment,
    PrepStep,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeVersion,
    StorageRule,
    hash_content,
)
from planning.services.graph import MAX_DEPTH, exclusion_tags

from .conftest import make_household

pytestmark = pytest.mark.django_db


@pytest.fixture
def rule():
    return StorageRule.objects.create(slug="cooked", food_type="Cooked", fridge_days=4)


@pytest.fixture
def frozen_rule():
    return StorageRule.objects.create(slug="soup", food_type="Soup", fridge_days=3, freezer_days=90)


def ingredient(slug, tags=(), owner=None):
    return Ingredient.objects.create(
        owner=owner,
        slug=slug,
        name=slug.replace("-", " ").title(),
        category="other",
        unit_dimension="mass",
        exclusion_tags=list(tags),
    )


def recipe(slug, kind="dish", owner=None):
    return Recipe.objects.create(slug=slug, kind=kind, provenance_source="original", owner=owner)


def version(
    rec,
    rule,
    *,
    number=1,
    household=None,
    title=None,
    ingredients=(),
    components=(),
    equipment=(),
    sealed=True,
    cuisine=(),
    category=(),
    summary="",
):
    component = rec.kind == "component"
    v = RecipeVersion.objects.create(
        recipe=rec,
        household=household,
        number=number,
        title=title or rec.slug.replace("-", " ").title(),
        summary=summary,
        yield_amount=Decimal("500" if component else "4"),
        yield_unit="g" if component else "count",
        serving_amount=Decimal("100") if component else None,
        storage_rule=rule,
        cuisine_tags=list(cuisine),
        category_tags=list(category),
        content_hash=hash_content([rec.slug, number]),
    )
    for item in ingredients:
        RecipeIngredient.objects.create(version=v, ingredient=item, amount=Decimal(10), unit="g")
    for child in components:
        RecipeComponent.objects.create(parent=v, child=child, amount=Decimal(100), unit="g")
    v.equipment.set(equipment)
    if sealed:
        v.seal()
    return v


def dish(slug, rule, **kwargs):
    return version(recipe(slug, owner=kwargs.get("household")), rule, **kwargs)


def component(slug, rule, **kwargs):
    return version(recipe(slug, "component", owner=kwargs.get("household")), rule, **kwargs)


def snapshot(household, **fields):
    return build_snapshot(household, PlanRequest(**{"days": 3, "meals": ["dinner"], **fields}))


def ids(summaries):
    return [s.recipe_id for s in summaries]


@pytest.fixture
def eater(home):
    return HouseholdMember.objects.create(household=home, name="Me", is_owner=True)


def test_nested_exclusion_is_filtered(home, eater, rule):
    home.allergens = [{"name": "Sesame", "custom": False}]
    home.save()
    sesame = ingredient("tahini", tags=["sesame"])
    rice = ingredient("rice")
    sauce = component("sauce", rule, ingredients=[sesame])
    base = component("base", rule, ingredients=[rice], components=[sauce])
    bowl = dish("bowl", rule, ingredients=[rice], components=[base])
    plain = dish("plain", rule, ingredients=[rice])

    result = shortlist(snapshot(home))

    assert "sesame" in exclusion_tags(bowl)  # same answer as the graph service
    assert ids(result) == [plain.recipe_id]


def test_member_exclusion_only_for_requested_eaters(home, eater, rule):
    guest = HouseholdMember.objects.create(
        household=home, name="Guest", position=1, allergens=[{"name": "Fish", "custom": False}]
    )
    salmon = dish("salmon", rule, ingredients=[ingredient("salmon", tags=["fish"])])

    assert ids(shortlist(snapshot(home))) == []
    assert ids(shortlist(snapshot(home, eaters=[eater.pk]))) == [salmon.recipe_id]
    assert ids(shortlist(snapshot(home, eaters=[guest.pk]))) == []


def test_firm_diet_filters_by_tag(home, eater, rule):
    eater.diet = [{"name": "Vegan", "firm": True, "custom": False}]
    eater.save()
    honey = component("honey-glaze", rule, ingredients=[ingredient("honey", ["animal-product"])])
    dish("glazed-carrots", rule, components=[honey])
    tofu = dish("tofu", rule, ingredients=[ingredient("tofu", ["soy"])])

    assert ids(shortlist(snapshot(home))) == [tofu.recipe_id]


def test_custom_exclusion_filters_by_ingredient(home, eater, rule):
    eater.allergens = [{"name": "Cilantro", "custom": True}]
    eater.save()
    salsa = component("salsa", rule, ingredients=[ingredient("cilantro")])
    dish("tacos", rule, components=[salsa])
    soup = dish("soup", rule, ingredients=[ingredient("lentils")])

    assert ids(shortlist(snapshot(home))) == [soup.recipe_id]


def test_missing_equipment_is_filtered(home, eater, rule):
    blender = Equipment.objects.create(slug="blender", name="Blender")
    wok = Equipment.objects.create(slug="wok", name="Wok")
    OwnedEquipment.objects.create(household=home, equipment=wok)
    puree = component("puree", rule, equipment=[blender])
    dish("soup", rule, components=[puree])
    dish("smoothie", rule, equipment=[blender])
    stir_fry = dish("stir-fry", rule, equipment=[wok])

    assert ids(shortlist(snapshot(home))) == [stir_fry.recipe_id]

    OwnedEquipment.objects.create(household=home, equipment=blender)
    assert len(shortlist(snapshot(home))) == 4  # the puree component now fits too


def test_other_households_private_recipes_never_appear(home, eater, rule, other):
    shared = dish("shared", rule)
    dish("theirs", rule, household=other)
    version(shared.recipe, rule, number=2, household=other, title="Their edit")
    secret = component("secret", rule, household=other)
    dish("uses-secret", rule, components=[secret])  # a shared dish can't reach their component
    mine = dish("mine", rule, household=home)

    result = shortlist(snapshot(home))

    assert ids(result) == [mine.recipe_id, shared.recipe_id]
    assert result[1].version_id == shared.pk
    assert all(s.title != "Their edit" for s in result)


def test_own_edit_wins_over_newer_shared_version(home, eater, rule):
    v1 = dish("chili", rule)
    mine = version(v1.recipe, rule, number=2, household=home, title="My chili")
    version(v1.recipe, rule, number=3, title="Seed update")

    [summary] = shortlist(snapshot(home))

    assert summary.version_id == mine.pk
    assert summary.title == "My chili"
    assert summary.own_edit


def test_unsealed_versions_are_skipped(home, eater, rule):
    draft_only = dish("draft-only", rule, sealed=False)
    v1 = dish("stew", rule)
    version(v1.recipe, rule, number=2, household=home, sealed=False)
    open_child = component("open-child", rule, sealed=False)
    dish("uses-open-child", rule, components=[open_child])

    result = shortlist(snapshot(home))

    assert ids(result) == [v1.recipe_id]
    assert result[0].version_id == v1.pk
    assert draft_only.recipe_id not in ids(current_versions(home))


def test_too_deep_component_graph_is_filtered(home, eater, rule):
    levels = [component("level-0", rule)]
    for n in range(1, MAX_DEPTH + 1):
        levels.append(component(f"level-{n}", rule, components=[levels[-1]]))
    fits = dish("fits", rule, components=[levels[MAX_DEPTH - 1]])  # MAX_DEPTH levels below
    too_deep = dish("too-deep", rule, components=[levels[MAX_DEPTH]])
    uses_dish = dish("uses-dish", rule, components=[fits])  # only components nest

    result = {s.recipe_id for s in shortlist(snapshot(home))}

    assert fits.recipe_id in result
    assert too_deep.recipe_id not in result
    assert uses_dish.recipe_id not in result


def test_summary_carries_ids_and_storage(home, eater, rule, frozen_rule):
    soup = dish("soup", frozen_rule, cuisine=["Thai"], summary="A  warm soup. " * 40)
    stew = dish("stew", rule)

    by_id = {s.recipe_id: s for s in shortlist(snapshot(home))}

    assert by_id[soup.recipe_id].version_id == soup.pk
    assert by_id[soup.recipe_id].fridge_days == 3
    assert by_id[soup.recipe_id].freezes
    assert by_id[soup.recipe_id].freezer_days == 90
    assert by_id[soup.recipe_id].yield_amount == "4"
    assert not by_id[stew.recipe_id].freezes
    assert len(by_id[soup.recipe_id].summary) <= 160
    assert set(RecipeSummary.model_fields) >= {"recipe_id", "version_id", "fridge_days", "freezes"}
    assert not {"steps", "ingredients", "instructions"} & set(RecipeSummary.model_fields)


def test_minutes_come_from_steps(home, eater, rule):
    v = RecipeVersion.objects.create(
        recipe=recipe("roast"),
        number=1,
        title="Roast",
        yield_amount=Decimal(4),
        yield_unit="count",
        storage_rule=rule,
        content_hash="x",
    )
    PrepStep.objects.create(version=v, key="a", position=1, text="Chop.", active_minutes=10)
    PrepStep.objects.create(version=v, key="b", position=2, text="Roast.", hands_off_minutes=40)
    v.seal()

    [summary] = shortlist(snapshot(home))

    assert (summary.total_minutes, summary.hands_off_minutes) == (50, 40)


def test_snacks_only_when_requested(home, eater, rule):
    snack = version(recipe("apple", "snack"), rule)
    meal = dish("dinner", rule)

    assert ids(shortlist(snapshot(home))) == [meal.recipe_id]
    assert set(ids(shortlist(snapshot(home, meals=["dinner", "snack"])))) == {
        meal.recipe_id,
        snack.recipe_id,
    }


def test_order_is_deterministic(home, eater, rule):
    home.cuisines = ["Thai"]
    home.dislikes = ["olive"]
    home.save()
    rice = component("rice", rule)
    olives = dish("a-olive-dish", rule, ingredients=[ingredient("olive")])
    plain = dish("b-plain", rule)
    thai = dish("c-thai", rule, cuisine=["Thai"])
    mine = dish("d-mine", rule, household=home)
    fav = dish("e-fav", rule)
    FavoriteRecipe.objects.create(household=home, recipe=fav.recipe)

    result = ids(shortlist(snapshot(home)))

    assert result == [
        fav.recipe_id,
        mine.recipe_id,
        thai.recipe_id,
        plain.recipe_id,
        olives.recipe_id,
        rice.recipe_id,
    ]
    assert ids(shortlist(snapshot(home))) == result


def test_at_most_forty(home, eater, rule):
    for n in range(MAX_SUMMARIES + 5):
        dish(f"dish-{n:02}", rule)

    result = shortlist(snapshot(home))

    assert len(result) == MAX_SUMMARIES
    assert len(set(ids(result))) == MAX_SUMMARIES
    assert ids(shortlist(snapshot(home))) == ids(result)  # stable within a day


def test_large_library_rotates_by_day_not_alphabet(home, eater, rule):
    for n in range(MAX_SUMMARIES * 2):
        dish(f"dish-{n:03}", rule)

    with patch("ai.shortlist.date") as fake:
        fake.today.return_value = date(2026, 12, 1)
        monday = ids(shortlist(snapshot(home)))
        fake.today.return_value = date(2026, 12, 2)
        tuesday = ids(shortlist(snapshot(home)))

    titles = [s.title for s in shortlist(snapshot(home))]
    assert titles != sorted(titles)
    assert set(monday) != set(tuesday)


def test_breakfast_keeps_places_and_drops_out_without_breakfast(home, eater, rule):
    for n in range(MAX_SUMMARIES + 5):
        dish(f"dinner-{n:02}", rule)
    oats = [dish(f"oats-{n}", rule, category=["breakfast"]) for n in range(BREAKFAST_SLOTS + 2)]
    oat_ids = {v.recipe_id for v in oats}

    with_breakfast = ids(shortlist(snapshot(home, meals=["breakfast", "dinner"])))
    dinner_only = ids(shortlist(snapshot(home)))

    assert len(oat_ids & set(with_breakfast)) >= BREAKFAST_SLOTS
    assert not oat_ids & set(dinner_only)


def test_components_keep_places_among_many_dishes(home, eater, rule):
    for n in range(MAX_SUMMARIES + 5):
        dish(f"dish-{n:02}", rule)
    sauces = [component(f"sauce-{n:02}", rule) for n in range(COMPONENT_SLOTS + 2)]

    result = shortlist(snapshot(home))

    assert len(result) == MAX_SUMMARIES
    kinds = [s.kind for s in result]
    assert kinds == ["dish"] * (MAX_SUMMARIES - COMPONENT_SLOTS) + ["component"] * COMPONENT_SLOTS
    assert set(ids(result[-COMPONENT_SLOTS:])) < {v.recipe_id for v in sauces}


def test_components_fill_places_dishes_leave(home, eater, rule):
    meal = dish("only-dish", rule)
    sauces = [component(f"sauce-{n:02}", rule) for n in range(COMPONENT_SLOTS + 2)]

    result = ids(shortlist(snapshot(home)))
    assert result[0] == meal.recipe_id
    assert sorted(result[1:]) == sorted(v.recipe_id for v in sauces)


def _count_queries(household):
    snap = snapshot(household)
    with CaptureQueriesContext(connection) as ctx:
        shortlist(snap)
    return len(ctx.captured_queries)


def test_queries_do_not_grow_with_recipes(home, eater, rule):
    sauce = component("sauce", rule, ingredients=[ingredient("salt")])
    dish("first", rule, components=[sauce])
    small = _count_queries(home)

    for n in range(30):
        inner = component(f"inner-{n}", rule, ingredients=[ingredient(f"i-{n}")])
        middle = component(f"middle-{n}", rule, components=[inner])
        dish(f"dish-{n}", rule, components=[middle], equipment=[])

    assert _count_queries(home) <= small + 4  # one extra level: two queries, plus slack
    assert _count_queries(make_household("empty")) <= small


def test_shortlist_uses_snapshot_household(home, eater, rule, other):
    dish("theirs", rule, household=other)
    HouseholdMember.objects.create(household=other, name="Them", is_owner=True)

    assert ids(shortlist(snapshot(home))) == []
    assert len(shortlist(snapshot(other))) == 1


def test_seed_matches_the_graph_service(tmp_path, home, eater):
    """On the real seed (every record reviewed), the shortlist filters exactly the recipes the
    graph service's flattened exclusion tags and equipment rule out."""
    root = tmp_path / "seed"
    shutil.copytree(Path(settings.BASE_DIR) / "seed", root)
    for path in root.rglob("*.yaml"):
        path.write_text(path.read_text().replace("reviewed: false", "reviewed: true"))
    call_command("load_seed", "--seed-dir", str(root), stdout=StringIO(), stderr=StringIO())
    eater.diet = [{"name": "Vegetarian", "firm": True, "custom": False}]
    eater.allergens = [{"name": "Sesame", "custom": False}]
    eater.save()
    kit = Equipment.objects.exclude(slug__in=["air-fryer", "food-processor"])
    for item in kit:
        OwnedEquipment.objects.create(household=home, equipment=item)

    snap = snapshot(home, meals=["breakfast", "dinner", "snack"])
    result = {s.version_id for s in shortlist(snap, limit=1000)}

    owned = set(kit.values_list("pk", flat=True))
    expected = set()
    for v in current_versions(home):
        tags = exclusion_tags(v)
        needs = set()
        for child in _closure(v):
            needs |= set(child.equipment.values_list("pk", flat=True))
        if not tags & set(snap.excluded_tags) and needs <= owned:
            expected.add(v.pk)
    assert Recipe.objects.count() > 40
    assert 0 < len(expected) < len(current_versions(home))
    assert result == expected


def _closure(v):
    found = [v]
    for line in v.components.select_related("child"):
        found += _closure(line.child)
    return found
