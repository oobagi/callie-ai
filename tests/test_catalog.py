"""Catalog models (#6): ownership, slugs, immutable versions, and database constraints."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, RestrictedError

from accounts.models import Household
from catalog.models import (
    Equipment,
    FavoriteRecipe,
    ImmutableVersionError,
    Ingredient,
    OwnedEquipment,
    PrepStep,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeVersion,
    StorageRule,
    StorageSource,
    hash_content,
)

SEED = Path(settings.BASE_DIR) / "seed"
pytestmark = pytest.mark.django_db


def household(name):
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    return Household.objects.create(owner=user, name=name)


def rule(slug="cooked-leftovers"):
    return StorageRule.objects.create(slug=slug, food_type="Cooked leftovers", fridge_days=3)


def ingredient(slug="rice", dimension="mass", owner=None, **fields):
    return Ingredient.objects.create(
        slug=slug, name=slug, category="other", unit_dimension=dimension, owner=owner, **fields
    )


def version(recipe, number=1, **fields):
    defaults = {
        "title": recipe.slug,
        "yield_amount": Decimal("2"),
        "yield_unit": "count",
        "storage_rule": fields.pop("storage_rule", None) or rule(f"rule-{recipe.slug}-{number}"),
        "content_hash": hash_content({"slug": recipe.slug, "n": number}),
        "household": recipe.owner,
    }
    defaults.update(fields)
    return RecipeVersion.objects.create(recipe=recipe, number=number, **defaults)


def integrity_error(make):
    with pytest.raises(IntegrityError), transaction.atomic():
        make()


# Seed format fit: the sample YAML on main maps onto these models field for field.


def load_samples():
    """Minimal mapping of the seed samples; the real loader is `load_seed` (#23)."""
    data = {
        name: yaml.safe_load((SEED / f"{name}.yaml").read_text())
        for name in ("ingredients", "equipment", "storage_rules")
    }
    for row in data["ingredients"]["ingredients"]:
        nutrients = row.get("nutrients") or {}
        portion = nutrients.get("portion") or {}
        Ingredient.objects.create(
            slug=row["slug"],
            name=row["name"],
            aliases=row["aliases"],
            category=row["category"],
            unit_dimension=row["dimension"],
            exclusion_tags=row["exclusion_tags"],
            shoppable=row.get("shoppable", True),
            kcal=_dec(nutrients.get("kcal")),
            carbs_g=_dec(nutrients.get("carbs_g")),
            protein_g=_dec(nutrients.get("protein_g")),
            fat_g=_dec(nutrients.get("fat_g")),
            fdc_id=nutrients.get("fdc_id"),
            fdc_data_type=nutrients.get("data_type", ""),
            fdc_description=nutrients.get("fdc_description", ""),
            portion_description=portion.get("description", ""),
            portion_grams=_dec(portion.get("grams")),
            portion_ml=_dec(portion.get("ml")),
            provenance=row["provenance"],
            reviewed=row["reviewed"],
        )
    for row in data["equipment"]["equipment"]:
        Equipment.objects.create(slug=row["slug"], name=row["name"], provenance=row["provenance"])
    for row in data["storage_rules"]["storage_rules"]:
        storage = StorageRule.objects.create(
            slug=row["slug"],
            food_type=row["food_type"],
            fridge_days=row["fridge_days"],
            freezer_days=row["freezer_days"],
            reheat_note=row["reheat_note"],
        )
        for i, source in enumerate(row["sources"]):
            StorageSource.objects.create(rule=storage, position=i, **source)
    # Components before the dishes that use them.
    for slug in ("steamed-white-rice", "hard-cooked-eggs", "rice-bowl-with-egg"):
        load_recipe(yaml.safe_load((SEED / "recipes" / f"{slug}.yaml").read_text()))


def _dec(value):
    return None if value is None else Decimal(str(value))


def load_recipe(row):
    provenance = row["provenance"]
    recipe = Recipe.objects.create(
        slug=row["slug"],
        kind=row["kind"],
        provenance_source=provenance["source"],
        provenance_reference=provenance.get("reference", ""),
        provenance_author=provenance.get("author", ""),
        provenance_notes=provenance.get("notes", ""),
    )
    serving = row.get("serving_amount")
    v = RecipeVersion(
        recipe=recipe,
        number=1,
        title=row["title"],
        summary=row["summary"],
        yield_amount=_dec(row["yield"]["amount"]),
        yield_unit=row["yield"]["unit"],
        serving_amount=_dec(serving["amount"]) if serving else None,
        storage_rule=StorageRule.objects.get(slug=row["storage_rule"]),
        cuisine_tags=row["tags"]["cuisine"],
        category_tags=row["tags"]["category"],
        content_hash=hash_content(row),
    )
    v.full_clean()
    v.save()
    v.equipment.set(Equipment.objects.filter(slug__in=row["equipment"]))
    for i, line in enumerate(row["ingredients"]):
        item = RecipeIngredient(
            version=v,
            ingredient=Ingredient.objects.get(slug=line["ingredient"]),
            position=i,
            amount=_dec(line["amount"]),
            unit=line["unit"],
        )
        item.full_clean()
        item.save()
    for i, line in enumerate(row["components"]):
        child = Recipe.objects.get(slug=line["recipe"]).latest_version()
        part = RecipeComponent(
            parent=v, child=child, position=i, amount=_dec(line["amount"]), unit=line["unit"]
        )
        part.full_clean()
        part.save()
    steps = {}
    for i, step in enumerate(row["steps"]):
        steps[step["id"]] = PrepStep.objects.create(
            version=v,
            key=step["id"],
            position=i,
            text=step["text"],
            active_minutes=step["active_minutes"],
            hands_off_minutes=step["hands_off_minutes"],
        )
        steps[step["id"]].after.set([steps[key] for key in step["after"]])
    return v


def test_seed_samples_fit_the_models():
    load_samples()
    water = Ingredient.objects.get(slug="water")
    assert water.shoppable is False
    assert water.portion_ml == Decimal("1000")
    egg = Ingredient.objects.get(slug="egg-large")
    assert egg.exclusion_tags == ["egg", "animal-product"]
    assert egg.fat_g == Decimal("4.76")
    assert StorageRule.objects.get(slug="leftovers-with-hard-cooked-egg").sources.count() == 2
    assert StorageRule.objects.get(slug="hard-cooked-eggs").can_freeze is False

    rice = Recipe.objects.get(slug="steamed-white-rice").latest_version()
    assert rice.serving_amount == Decimal("150")
    assert rice.yield_unit == "g"
    bowl = Recipe.objects.get(slug="rice-bowl-with-egg").latest_version()
    assert bowl.components.get().child == rice
    assemble = bowl.steps.get(key="assemble")
    assert [s.key for s in assemble.after.all()] == ["cool-eggs"]
    assert list(bowl.steps.values_list("key", flat=True)) == ["boil-eggs", "cool-eggs", "assemble"]


# Immutable versions


def test_saved_version_cannot_change():
    v = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    v.title = "New title"
    with pytest.raises(ImmutableVersionError):
        v.save()
    with pytest.raises(ImmutableVersionError):
        RecipeVersion.objects.filter(pk=v.pk).update(title="New title")
    v.refresh_from_db()
    assert v.title == "soup"


def test_version_lines_cannot_change():
    v = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    line = RecipeIngredient.objects.create(
        version=v, ingredient=ingredient(), amount=Decimal("100"), unit="g"
    )
    step = PrepStep.objects.create(version=v, key="boil", position=0, text="Boil.")
    line.amount = Decimal("200")
    with pytest.raises(ImmutableVersionError):
        line.save()
    with pytest.raises(ImmutableVersionError):
        v.ingredients.update(amount=Decimal("200"))
    step.text = "Simmer."
    with pytest.raises(ImmutableVersionError):
        step.save()


def test_edit_makes_a_private_version_and_seed_stays_the_same():
    home, other = household("home"), household("other")
    seed = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    v1 = version(seed)
    v2 = version(seed, number=2, household=home, sealed=True, title="Our soup")
    assert seed.current_version_for(home) == v2
    assert seed.current_version_for(other) == v1
    assert seed.current_version_for(None) == v1
    assert seed.latest_version() == v1
    assert list(RecipeVersion.objects.visible_to(other)) == [v1]


def test_household_edit_wins_over_a_newer_seed_version():
    home, other = household("home"), household("other")
    seed = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    version(seed)
    mine = version(seed, number=2, household=home, sealed=True, title="Our soup")
    version(seed, number=3, title="Soup, updated")
    newer = version(seed, number=4, title="Soup, updated again")
    assert seed.current_version_for(home) == mine
    assert seed.current_version_for(other) == newer
    assert seed.current_version_for(None) == newer
    assert seed.latest_version() == newer


def test_household_newest_own_version_wins():
    home = household("home")
    seed = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    version(seed)
    version(seed, number=2, household=home, sealed=True, title="Our soup")
    newest = version(seed, number=3, household=home, sealed=True, title="Our soup, again")
    assert seed.current_version_for(home) == newest


def test_content_hash_is_stable_and_detects_changes():
    row = {"slug": "soup", "yield": {"amount": Decimal("2.0"), "unit": "count"}, "steps": []}
    same = {"steps": [], "yield": {"unit": "count", "amount": Decimal("2.0")}, "slug": "soup"}
    assert hash_content(row) == hash_content(same)
    assert len(hash_content(row)) == 64
    assert hash_content(row) != hash_content({**row, "slug": "stew"})


def test_content_hash_ignores_how_a_number_is_written():
    assert hash_content({"amount": 2}) == hash_content({"amount": 2.0})
    assert hash_content({"amount": 2}) == hash_content({"amount": Decimal("2.00")})
    assert hash_content({"amount": 0.5}) == hash_content({"amount": Decimal("0.50")})
    assert hash_content({"amount": 2}) != hash_content({"amount": 2.5})
    assert hash_content({"amount": 1}) != hash_content({"amount": True})


def test_content_hash_of_whole_and_fractional_numbers_is_unchanged():
    content = {"b": [1, 0.25, {"n": 120}], "a": "text", "flag": False, "none": None}
    old = hashlib.sha256(
        json.dumps(content, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    assert hash_content(content) == old


def test_version_numbers_are_unique_per_recipe():
    recipe = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    version(recipe)
    integrity_error(lambda: version(recipe, storage_rule=rule("other")))


# Delete protection


def test_component_versions_in_use_cannot_be_deleted():
    rice = Recipe.objects.create(slug="rice", kind="component", provenance_source="original")
    rice_v = version(rice, yield_unit="g", yield_amount=Decimal("1000"), serving_amount=150)
    bowl = version(Recipe.objects.create(slug="bowl", kind="dish", provenance_source="original"))
    RecipeComponent.objects.create(parent=bowl, child=rice_v, amount=Decimal("300"), unit="g")
    with pytest.raises(RestrictedError):
        rice_v.delete()
    with pytest.raises(RestrictedError):
        rice.delete()


def test_storage_rules_and_ingredients_in_use_cannot_be_deleted():
    v = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    rice = ingredient()
    RecipeIngredient.objects.create(version=v, ingredient=rice, amount=Decimal("1"), unit="g")
    with pytest.raises(ProtectedError):
        v.storage_rule.delete()
    with pytest.raises(RestrictedError):
        rice.delete()


# Slugs


def test_shared_slugs_are_unique():
    ingredient("rice")
    integrity_error(lambda: ingredient("rice"))
    Equipment.objects.create(slug="oven", name="Oven")
    integrity_error(lambda: Equipment.objects.create(slug="oven", name="Oven 2"))
    rule("leftovers")
    integrity_error(lambda: rule("leftovers"))
    Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    integrity_error(
        lambda: Recipe.objects.create(slug="soup", kind="snack", provenance_source="original")
    )


def test_household_slugs_are_unique_only_within_the_household():
    home, other = household("home"), household("other")
    ingredient("yuzu-kosho")
    ingredient("yuzu-kosho", owner=home)
    ingredient("yuzu-kosho", owner=other)
    integrity_error(lambda: ingredient("yuzu-kosho", owner=home))
    Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    Recipe.objects.create(slug="soup", kind="dish", provenance_source="ai", owner=home)
    integrity_error(
        lambda: Recipe.objects.create(slug="soup", kind="dish", provenance_source="ai", owner=home)
    )


@pytest.mark.parametrize("slug", ["Rice", "rice_bowl", "rice--bowl", "-rice", "rice-"])
def test_slug_format_is_enforced(slug):
    integrity_error(lambda: ingredient(slug))


# Household-only ingredients


def test_household_only_ingredients_stay_private():
    home, other = household("home"), household("other")
    shared = ingredient("rice")
    mine = ingredient("yuzu-kosho", owner=home)
    theirs = ingredient("gochujang", owner=other)
    assert set(Ingredient.objects.visible_to(home)) == {shared, mine}
    assert theirs not in Ingredient.objects.visible_to(home)
    assert list(Ingredient.objects.shared()) == [shared]


def test_household_only_ingredients_have_no_nutrients():
    home = household("home")
    integrity_error(
        lambda: ingredient(
            "yuzu-kosho",
            owner=home,
            kcal=1,
            carbs_g=1,
            protein_g=1,
            fat_g=1,
            fdc_id=1,
            fdc_data_type="sr_legacy",
        )
    )


def test_recipe_line_cannot_use_another_households_ingredient():
    home, other = household("home"), household("other")
    recipe = Recipe.objects.create(slug="soup", kind="dish", provenance_source="ai", owner=home)
    line = RecipeIngredient(
        version=version(recipe),
        ingredient=ingredient("gochujang", owner=other),
        amount=Decimal("10"),
        unit="g",
    )
    with pytest.raises(ValidationError):
        line.full_clean()


# Nutrients


NUTRIENTS = {"kcal": 70, "carbs_g": 0, "protein_g": 6, "fat_g": 5}


def test_nutrients_need_fdc_id_and_data_type():
    integrity_error(lambda: ingredient("rice", **NUTRIENTS))
    integrity_error(lambda: ingredient("rice", fdc_id=1, **NUTRIENTS))
    ingredient("rice", fdc_id=1, fdc_data_type="foundation", **NUTRIENTS)


def test_nutrients_are_all_or_none():
    integrity_error(lambda: ingredient("rice", kcal=1, fdc_id=1, fdc_data_type="foundation"))


def test_count_and_volume_nutrients_need_portion_weight():
    fdc = {"fdc_id": 1, "fdc_data_type": "sr_legacy", **NUTRIENTS}
    integrity_error(lambda: ingredient("egg", "count", **fdc))
    ingredient("egg", "count", portion_grams=50, **fdc)
    integrity_error(lambda: ingredient("milk", "volume", portion_grams=244, **fdc))
    ingredient("milk", "volume", portion_grams=244, portion_ml=240, **fdc)


def test_ingredient_without_nutrients_is_valid():
    rice = ingredient("rice")
    assert rice.has_nutrients is False
    assert rice.unit == "g"
    assert rice.shoppable is True


def test_exclusion_tags_use_the_seed_vocabulary():
    bad = Ingredient(
        slug="x", name="x", category="other", unit_dimension="mass", exclusion_tags=["nuts"]
    )
    with pytest.raises(ValidationError):
        bad.full_clean()


# Amounts, yields, and storage


def test_amounts_and_yields_must_be_positive():
    recipe = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    integrity_error(lambda: version(recipe, yield_amount=Decimal("0")))
    v = version(recipe)
    integrity_error(
        lambda: RecipeIngredient.objects.create(
            version=v, ingredient=ingredient(), amount=Decimal("0"), unit="g"
        )
    )


def test_recipe_line_must_use_the_ingredient_unit():
    v = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    line = RecipeIngredient(version=v, ingredient=ingredient(), amount=Decimal("1"), unit="mL")
    with pytest.raises(ValidationError):
        line.full_clean()


def test_serving_amount_is_for_components_only():
    dish = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    with pytest.raises(ValidationError):
        RecipeVersion(recipe=dish, yield_unit="count", serving_amount=1).clean()
    with pytest.raises(ValidationError):
        RecipeVersion(recipe=dish, yield_unit="g").clean()
    rice = Recipe.objects.create(slug="rice", kind="component", provenance_source="original")
    with pytest.raises(ValidationError):
        RecipeVersion(recipe=rice, yield_unit="g").clean()


def test_only_components_can_be_components():
    soup = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    bowl = version(Recipe.objects.create(slug="bowl", kind="dish", provenance_source="original"))
    part = RecipeComponent(parent=bowl, child=soup, amount=Decimal("1"), unit="count")
    with pytest.raises(ValidationError):
        part.full_clean()
    integrity_error(
        lambda: RecipeComponent.objects.create(
            parent=bowl, child=bowl, amount=Decimal("1"), unit="count"
        )
    )


def test_storage_days_are_positive_and_freezer_can_be_none():
    StorageRule.objects.create(slug="eggs", food_type="Eggs", fridge_days=7, freezer_days=None)
    integrity_error(lambda: StorageRule.objects.create(slug="a", food_type="A", fridge_days=0))
    integrity_error(
        lambda: StorageRule.objects.create(slug="b", food_type="B", fridge_days=3, freezer_days=0)
    )


def test_adapted_recipes_need_a_reference_and_notes():
    integrity_error(
        lambda: Recipe.objects.create(slug="soup", kind="dish", provenance_source="adapted")
    )
    Recipe.objects.create(
        slug="soup",
        kind="dish",
        provenance_source="adapted",
        provenance_reference="https://example.com/soup",
        provenance_notes="Halved the salt.",
    )


def test_step_keys_are_unique_per_version():
    v = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    PrepStep.objects.create(version=v, key="boil", position=0, text="Boil.")
    integrity_error(lambda: PrepStep.objects.create(version=v, key="boil", position=1, text="x"))


# Equipment and favorites


def test_households_mark_owned_equipment():
    home = household("home")
    oven = Equipment.objects.create(slug="oven", name="Oven")
    Equipment.objects.create(slug="wok", name="Wok")
    home.equipment.add(oven)
    assert list(home.equipment.all()) == [oven]
    integrity_error(lambda: OwnedEquipment.objects.create(household=home, equipment=oven))


def test_one_favorite_per_household_and_recipe():
    home = household("home")
    soup = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    FavoriteRecipe.objects.create(household=home, recipe=soup)
    integrity_error(lambda: FavoriteRecipe.objects.create(household=home, recipe=soup))


def test_deleting_a_household_removes_its_private_catalog_rows():
    home = household("home")
    ingredient("yuzu-kosho", owner=home)
    seed = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    version(seed)
    version(seed, number=2, household=home)
    FavoriteRecipe.objects.create(household=home, recipe=seed)
    home.delete()
    assert not Ingredient.objects.exists()
    assert list(seed.versions.values_list("number", flat=True)) == [1]


# Admin


@pytest.mark.parametrize(
    "model",
    [
        "ingredient",
        "equipment",
        "ownedequipment",
        "storagerule",
        "recipe",
        "recipeversion",
        "favoriterecipe",
    ],
)
def test_catalog_tables_show_in_admin(client, model):
    admin = get_user_model().objects.create_superuser("admin", "admin@example.com", "pw-12345!")
    client.force_login(admin)
    load_samples()
    assert client.get(f"/admin/catalog/{model}/").status_code == 200
    obj = {"recipe": Recipe, "recipeversion": RecipeVersion, "storagerule": StorageRule}.get(model)
    if obj:
        assert (
            client.get(f"/admin/catalog/{model}/{obj.objects.first().pk}/change/").status_code
            == 200
        )


# Sealed versions


def _sealed_soup():
    v = version(Recipe.objects.create(slug="soup", kind="dish", provenance_source="original"))
    line = RecipeIngredient.objects.create(
        version=v, ingredient=ingredient(), amount=Decimal("100"), unit="g"
    )
    first = PrepStep.objects.create(version=v, key="boil", position=0, text="Boil.")
    second = PrepStep.objects.create(version=v, key="serve", position=1, text="Serve.")
    second.after.add(first)
    v.equipment.add(Equipment.objects.create(slug="pot", name="Pot"))
    v.seal()
    return v, line, first, second


def test_sealed_version_rows_cannot_be_added_or_removed():
    v, line, first, second = _sealed_soup()
    assert RecipeVersion.objects.get(pk=v.pk).sealed
    with pytest.raises(ImmutableVersionError):
        RecipeIngredient.objects.create(
            version=v, ingredient=ingredient("salt"), amount=Decimal("1"), unit="g"
        )
    with pytest.raises(ImmutableVersionError):
        RecipeIngredient.objects.bulk_create(
            [RecipeIngredient(version=v, ingredient=line.ingredient, amount=1, unit="g")]
        )
    with pytest.raises(ImmutableVersionError):
        PrepStep.objects.create(version=v, key="rest", position=2, text="Rest.")
    with pytest.raises(ImmutableVersionError):
        line.delete()
    with pytest.raises(ImmutableVersionError):
        v.ingredients.all().delete()
    # m2m writes run in their own atomic block; keep the test transaction usable.
    with pytest.raises(ImmutableVersionError), transaction.atomic():
        v.equipment.clear()
    with pytest.raises(ImmutableVersionError), transaction.atomic():
        second.after.clear()
    with pytest.raises(ImmutableVersionError):
        RecipeIngredient._base_manager.filter(pk=line.pk).update(amount=Decimal("5"))
    assert v.ingredients.count() == 1 and v.steps.count() == 2 and v.equipment.count() == 1


def test_household_delete_cascades_through_its_private_recipes():
    home = household("home")
    mine = ingredient("my-spice", owner=home)
    comp = Recipe.objects.create(
        slug="my-rice", kind="component", provenance_source="user", owner=home
    )
    comp_v = version(
        comp, household=home, yield_unit="g", yield_amount=Decimal("500"), serving_amount=100
    )
    dish = Recipe.objects.create(slug="my-bowl", kind="dish", provenance_source="user", owner=home)
    dish_v = version(dish, household=home)
    RecipeIngredient.objects.create(version=dish_v, ingredient=mine, amount=1, unit="g")
    RecipeComponent.objects.create(parent=dish_v, child=comp_v, amount=100, unit="g")
    dish_v.seal()
    comp_v.seal()
    home.delete()
    assert not RecipeVersion.objects.filter(pk__in=[dish_v.pk, comp_v.pk]).exists()


def test_current_version_skips_an_unsealed_household_draft():
    home = household("home")
    seed = Recipe.objects.create(slug="soup", kind="dish", provenance_source="original")
    v1 = version(seed)
    version(seed, number=2, household=home, title="Draft soup")
    assert seed.current_version_for(home) == v1
