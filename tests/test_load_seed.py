"""`load_seed` (#23): validate first, load reviewed records by slug, version changed recipes."""

import shutil
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
import yaml
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.models import Household
from catalog.models import (
    Equipment,
    Ingredient,
    PrepStep,
    Recipe,
    RecipeComponent,
    RecipeIngredient,
    RecipeVersion,
    StorageRule,
    StorageSource,
    hash_content,
)
from catalog.services import seed_loader

SEED = Path(settings.BASE_DIR) / "seed"
MODELS = (
    Ingredient,
    Equipment,
    StorageRule,
    StorageSource,
    Recipe,
    RecipeVersion,
    RecipeIngredient,
    RecipeComponent,
    PrepStep,
)
pytestmark = pytest.mark.django_db


def copy_seed(tmp_path, reviewed=True):
    """A copy of the real seed/ folder, with every record flipped to reviewed if asked."""
    root = tmp_path / "seed"
    shutil.copytree(SEED, root)
    if reviewed:
        for path in root.rglob("*.yaml"):
            path.write_text(path.read_text().replace("reviewed: false", "reviewed: true"))
    return root


def edit_recipe(root, slug, change):
    path = root / "recipes" / f"{slug}.yaml"
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def edit_list(root, name, key, slug, change):
    path = root / f"{name}.yaml"
    data = yaml.safe_load(path.read_text())
    change(next(row for row in data[key] if row["slug"] == slug))
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def run(root, *args):
    out = StringIO()
    call_command("load_seed", "--seed-dir", str(root), *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def counts():
    return {model.__name__: model.objects.count() for model in MODELS}


def recipe_count(root):
    return len(seed_loader._read(root)["recipes"])


def users_of(root, slug):
    """Recipes that use `slug` as a component, directly or through another component."""
    rows = seed_loader._read(root)["recipes"]
    found, todo = set(), [slug]
    while todo:
        child = todo.pop()
        for row in rows:
            if row["slug"] not in found and any(c["recipe"] == child for c in row["components"]):
                found.add(row["slug"])
                todo.append(row["slug"])
    return found


# The real seed folder


def test_real_seed_validates_and_loads_only_reviewed_records():
    out = StringIO()
    call_command("load_seed", stdout=out)
    rows = [row for kind in seed_loader._read(SEED).values() for row in kind]
    reviewed = sum(row["reviewed"] is True for row in rows)
    loaded = sum(model.objects.count() for model in (Ingredient, Equipment, StorageRule, Recipe))
    assert loaded == reviewed
    assert f"Total: {reviewed} created, 0 updated, 0 unchanged, {len(rows) - reviewed} skipped" in (
        out.getvalue()
    )


def test_full_load_of_the_real_seed_files(tmp_path):
    root = copy_seed(tmp_path)
    out = run(root)

    files = seed_loader._read(root)
    assert Ingredient.objects.count() == len(files["ingredients"])
    assert Equipment.objects.count() == len(files["equipment"])
    assert StorageRule.objects.count() == len(files["storage rules"])
    assert Recipe.objects.count() == len(files["recipes"])
    assert RecipeVersion.objects.count() == len(files["recipes"])
    total = sum(len(rows) for rows in files.values())
    assert f"Total: {total} created, 0 updated, 0 unchanged, 0 skipped" in out


def test_loaded_rows_match_the_seed(tmp_path):
    run(copy_seed(tmp_path))

    water = Ingredient.objects.get(slug="water")
    assert water.unit_dimension == "volume"
    assert water.shoppable is False
    assert water.portion_ml == Decimal("1000")
    assert water.reviewed is True
    egg = Ingredient.objects.get(slug="egg-large")
    assert egg.exclusion_tags == ["egg", "animal-product"]
    assert egg.fat_g == Decimal("4.76")

    rule = StorageRule.objects.get(slug="leftovers-with-hard-cooked-egg")
    assert rule.freezer_days is None
    assert [s.title for s in rule.sources.all()] == [
        "USDA FSIS: Leftovers and Food Safety",
        "FoodSafety.gov: Cold Food Storage Chart",
    ]

    rice = Recipe.objects.get(slug="steamed-white-rice").latest_version()
    assert rice.serving_amount == Decimal("150")
    bowl = Recipe.objects.get(slug="rice-bowl-with-egg").latest_version()
    assert bowl.number == 1
    assert bowl.storage_rule.slug == "leftovers-with-hard-cooked-egg"
    assert sorted(bowl.equipment.values_list("slug", flat=True)) == [
        "saucepan-with-lid",
        "stovetop",
    ]
    assert [(i.ingredient.slug, i.amount, i.unit) for i in bowl.ingredients.all()] == [
        ("egg-large", Decimal("2"), "count"),
        ("water", Decimal("1000"), "mL"),
        ("soy-sauce", Decimal("15"), "mL"),
    ]
    part = bowl.components.get()
    assert (part.child, part.amount, part.unit) == (rice, Decimal("300"), "g")
    assert list(bowl.steps.values_list("key", flat=True)) == ["boil-eggs", "cool-eggs", "assemble"]
    assert [s.key for s in bowl.steps.get(key="assemble").after.all()] == ["cool-eggs"]
    assert not bowl.steps.get(key="boil-eggs").after.exists()


def test_seed_records_are_owned_by_no_household(tmp_path):
    run(copy_seed(tmp_path))
    assert not Ingredient.objects.filter(owner__isnull=False).exists()
    assert not Recipe.objects.filter(owner__isnull=False).exists()
    assert not RecipeVersion.objects.filter(household__isnull=False).exists()


# Idempotency


def test_second_run_creates_nothing(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    before = counts()
    hashes = list(RecipeVersion.objects.values_list("id", "content_hash"))

    out = run(root)

    assert counts() == before
    assert list(RecipeVersion.objects.values_list("id", "content_hash")) == hashes
    total = sum(len(rows) for rows in seed_loader._read(root).values())
    assert f"Total: 0 created, 0 updated, {total} unchanged, 0 skipped" in out


def test_changed_ingredient_updates_in_place(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    egg_id = Ingredient.objects.get(slug="egg-large").id

    edit_list(root, "ingredients", "ingredients", "egg-large", lambda r: r.update(name="Egg"))
    out = run(root)

    assert Ingredient.objects.get(slug="egg-large").id == egg_id
    assert Ingredient.objects.get(slug="egg-large").name == "Egg"
    others = len(seed_loader._read(root)["ingredients"]) - 1
    assert f"ingredients: 0 created, 1 updated, {others} unchanged, 0 skipped" in out


def test_changed_storage_sources_are_replaced(tmp_path):
    root = copy_seed(tmp_path)
    run(root)

    edit_list(
        root,
        "storage_rules",
        "storage_rules",
        "hard-cooked-eggs",
        lambda r: r["sources"][0].update(says="Hard-cooked eggs: 7 days. Do not freeze."),
    )
    out = run(root)

    rule = StorageRule.objects.get(slug="hard-cooked-eggs")
    assert rule.sources.all()[0].says == "Hard-cooked eggs: 7 days. Do not freeze."
    others = len(seed_loader._read(root)["storage rules"]) - 1
    assert f"storage rules: 0 created, 1 updated, {others} unchanged, 0 skipped" in out


# Recipe versions


def test_changed_recipe_gets_a_new_version_and_old_stays(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    bowl = Recipe.objects.get(slug="rice-bowl-with-egg")
    old = bowl.latest_version()
    old_lines = list(old.ingredients.values_list("ingredient__slug", "amount"))
    old_steps = list(old.steps.values_list("key", "text"))

    def change(data):
        data["title"] = "Rice bowl with egg"
        data["ingredients"][2]["amount"] = 20

    edit_recipe(root, "rice-bowl-with-egg", change)
    out = run(root)

    new = bowl.latest_version()
    assert (old.number, new.number) == (1, 2)
    assert new.content_hash != old.content_hash
    assert new.title == "Rice bowl with egg"
    assert new.ingredients.get(ingredient__slug="soy-sauce").amount == Decimal("20")
    old.refresh_from_db()
    assert old.title == "Rice bowl with hard-cooked egg"
    assert list(old.ingredients.values_list("ingredient__slug", "amount")) == old_lines
    assert list(old.steps.values_list("key", "text")) == old_steps
    assert Recipe.objects.filter(slug="rice-bowl-with-egg").count() == 1
    others = recipe_count(root) - 1
    assert f"recipes: 0 created, 1 updated, {others} unchanged, 0 skipped" in out

    run(root)
    assert bowl.versions.count() == 2


def test_every_loaded_version_is_sealed(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    edit_recipe(root, "steamed-white-rice", lambda d: d.update(summary="Fluffy rice."))
    run(root)

    changed = 1 + len(users_of(root, "steamed-white-rice"))
    assert RecipeVersion.objects.count() == recipe_count(root) + changed
    assert not RecipeVersion.objects.filter(sealed=False).exists()


def test_changed_component_versions_its_parents(tmp_path):
    root = copy_seed(tmp_path)
    run(root)

    edit_recipe(root, "steamed-white-rice", lambda d: d.update(summary="Fluffy rice."))
    out = run(root)

    rice = Recipe.objects.get(slug="steamed-white-rice").latest_version()
    bowl = Recipe.objects.get(slug="rice-bowl-with-egg").latest_version()
    assert (rice.number, bowl.number) == (2, 2)
    assert bowl.components.get().child == rice
    changed = 1 + len(users_of(root, "steamed-white-rice"))
    others = recipe_count(root) - changed
    assert f"recipes: 0 created, {changed} updated, {others} unchanged, 0 skipped" in out


def test_provenance_change_updates_recipe_without_a_new_version(tmp_path):
    root = copy_seed(tmp_path)
    run(root)

    edit_recipe(root, "hard-cooked-eggs", lambda d: d["provenance"].update(notes="Checked."))
    run(root)

    eggs = Recipe.objects.get(slug="hard-cooked-eggs")
    assert eggs.provenance_notes == "Checked."
    assert eggs.versions.count() == 1


def test_writing_a_number_differently_makes_no_new_version(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    before = counts()

    def as_float(d):
        d["ingredients"][0]["amount"] = float(d["ingredients"][0]["amount"])
        d["yield"]["amount"] = float(d["yield"]["amount"])

    edit_recipe(root, "steamed-white-rice", as_float)
    assert "amount: 330.0" in (root / "recipes" / "steamed-white-rice.yaml").read_text()
    out = run(root)

    assert counts() == before
    assert "0 created, 0 updated" in out.splitlines()[-1]


def test_new_version_number_follows_household_edits(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    eggs = Recipe.objects.get(slug="hard-cooked-eggs")
    seed_v1 = eggs.latest_version()
    user = get_user_model().objects.create_user(username="cook", email="cook@example.com")
    home = Household.objects.create(owner=user, name="Home")
    RecipeVersion.objects.create(
        recipe=eggs,
        household=home,
        number=2,
        title="My eggs",
        yield_amount=seed_v1.yield_amount,
        yield_unit=seed_v1.yield_unit,
        serving_amount=seed_v1.serving_amount,
        storage_rule=seed_v1.storage_rule,
        content_hash=hash_content({"mine": True}),
    )

    edit_recipe(root, "hard-cooked-eggs", lambda d: d.update(summary="Eggs, boiled."))
    run(root)

    shared = eggs.latest_version()
    assert shared.number == 3
    assert shared.household is None
    assert eggs.versions.get(number=2).title == "My eggs"


# Skipping, validation, and --check


def test_unreviewed_records_are_skipped(tmp_path):
    root = copy_seed(tmp_path)
    edit_recipe(root, "rice-bowl-with-egg", lambda d: d.update(reviewed=False))
    out = run(root)

    assert not Recipe.objects.filter(slug="rice-bowl-with-egg").exists()
    assert Recipe.objects.filter(slug="steamed-white-rice").exists()
    loaded = recipe_count(root) - 1
    assert f"recipes: {loaded} created, 0 updated, 0 unchanged, 1 skipped" in out


def test_unreviewed_record_already_loaded_is_left_alone(tmp_path):
    root = copy_seed(tmp_path)
    run(root)
    edit_recipe(root, "rice-bowl-with-egg", lambda d: d.update(title="Changed", reviewed=False))
    run(root)
    bowl = Recipe.objects.get(slug="rice-bowl-with-egg")
    assert bowl.versions.count() == 1
    assert bowl.latest_version().title == "Rice bowl with hard-cooked egg"


def test_validation_error_writes_nothing(tmp_path):
    root = copy_seed(tmp_path)
    edit_recipe(
        root,
        "rice-bowl-with-egg",
        lambda d: d["ingredients"].append({"ingredient": "saffron", "amount": 1, "unit": "g"}),
    )
    before = counts()

    with pytest.raises(CommandError, match="Nothing was loaded"):
        run(root)

    assert counts() == before


def test_error_mid_load_rolls_back_everything(tmp_path, monkeypatch):
    root = copy_seed(tmp_path)

    def fail(row):
        raise RuntimeError("boom")

    monkeypatch.setattr(seed_loader, "_recipe", fail)
    with pytest.raises(RuntimeError):
        run(root)

    assert all(n == 0 for n in counts().values())


def test_check_validates_without_writing(tmp_path):
    root = copy_seed(tmp_path)
    out = run(root, "--check")
    total = sum(len(rows) for rows in seed_loader._read(root).values())
    assert f"Seed is valid: {total} reviewed, 0 skipped" in out
    assert all(n == 0 for n in counts().values())


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["ingredients"][0].update(amount=0.0001), "amount must be a positive number"),
        (lambda d: d["yield"].update(amount=0.0004), "yield: amount must be a positive number"),
    ],
)
def test_amount_that_rounds_to_zero_fails_check_cleanly(tmp_path, change, message):
    root = copy_seed(tmp_path)
    edit_recipe(root, "steamed-white-rice", change)
    for args in (["--check"], []):
        err = StringIO()
        with pytest.raises(CommandError, match="Nothing was loaded"):
            call_command("load_seed", "--seed-dir", str(root), *args, stderr=err)
        assert "steamed-white-rice" in err.getvalue()
        assert message in err.getvalue()
        assert "Traceback" not in err.getvalue()
    assert all(n == 0 for n in counts().values())


def test_amount_that_rounds_up_to_the_smallest_step_is_valid(tmp_path):
    root = copy_seed(tmp_path)
    edit_recipe(root, "steamed-white-rice", lambda d: d["ingredients"][0].update(amount=0.0005))
    run(root)
    line = RecipeIngredient.objects.filter(version__recipe__slug="steamed-white-rice").first()
    assert line.amount == Decimal("0.001")


def test_portion_that_rounds_to_zero_fails_check(tmp_path):
    root = copy_seed(tmp_path)

    def tiny(row):
        row.setdefault("nutrients", {}).setdefault("portion", {})["grams"] = 0.0001

    edit_list(root, "ingredients", "ingredients", "egg-large", tiny)
    err = StringIO()
    with pytest.raises(CommandError):
        call_command("load_seed", "--seed-dir", str(root), "--check", stderr=err)
    assert "nutrients.portion.grams" in err.getvalue()


def test_check_reports_errors(tmp_path):
    root = copy_seed(tmp_path)
    edit_recipe(root, "hard-cooked-eggs", lambda d: d.update(storage_rule="pickles"))
    err = StringIO()
    with pytest.raises(CommandError):
        call_command("load_seed", "--seed-dir", str(root), "--check", stderr=err)
    assert "unknown storage rule `pickles`" in err.getvalue()
