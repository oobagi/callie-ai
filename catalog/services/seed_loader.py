"""Load reviewed seed YAML into the shared catalog. Rules: docs/recipes.md#seed-pipeline.

Validates first and writes nothing if the seed has errors. Loads only `reviewed: true` records,
matched by slug and owned by no household. A reviewed recipe whose content changed gets a new
RecipeVersion; old versions stay as they were.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any

import yaml
from django.db import models, transaction
from django.db.models import Max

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
from catalog.seed import SeedError, validate_seed

KINDS = ("ingredients", "equipment", "storage rules", "recipes")
OUTCOMES = ("created", "updated", "unchanged", "skipped")


class SeedInvalid(Exception):
    """The seed failed validation. Nothing was written."""

    def __init__(self, errors: list[SeedError]) -> None:
        self.errors = errors
        super().__init__(f"{len(errors)} seed error(s)")


@dataclass
class LoadResult:
    """Counts per record kind and outcome (created, updated, unchanged, skipped)."""

    counts: dict[str, Counter] = field(default_factory=lambda: {k: Counter() for k in KINDS})

    def add(self, kind: str, outcome: str) -> None:
        self.counts[kind][outcome] += 1

    def total(self, outcome: str) -> int:
        return sum(c[outcome] for c in self.counts.values())


def check_seed(seed_dir: str | Path) -> LoadResult:
    """Validate without writing. Counts reviewed records (would load) and skipped ones."""
    errors = validate_seed(seed_dir)
    if errors:
        raise SeedInvalid(errors)
    result = LoadResult()
    for kind, rows in _read(Path(seed_dir)).items():
        for row in rows:
            result.add(kind, "reviewed" if row["reviewed"] is True else "skipped")
    return result


def load_seed(seed_dir: str | Path) -> LoadResult:
    """Validate, then load every reviewed record in one transaction."""
    errors = validate_seed(seed_dir)
    if errors:
        raise SeedInvalid(errors)
    data = _read(Path(seed_dir))
    result = LoadResult()
    with transaction.atomic():
        for row in data["ingredients"]:
            _load(result, "ingredients", row, _ingredient)
        for row in data["equipment"]:
            _load(result, "equipment", row, _equipment)
        for row in data["storage rules"]:
            _load(result, "storage rules", row, _storage_rule)
        for row in _components_first(data["recipes"]):
            _load(result, "recipes", row, _recipe)
    return result


def _read(root: Path) -> dict[str, list[dict[str, Any]]]:
    def listed(name: str, key: str) -> list[dict[str, Any]]:
        return yaml.safe_load((root / name).read_text(encoding="utf-8"))[key]

    return {
        "ingredients": listed("ingredients.yaml", "ingredients"),
        "equipment": listed("equipment.yaml", "equipment"),
        "storage rules": listed("storage_rules.yaml", "storage_rules"),
        "recipes": [
            yaml.safe_load(path.read_text(encoding="utf-8"))
            for path in sorted((root / "recipes").glob("*.yaml"))
        ],
    }


def _components_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_slug = {row["slug"]: row for row in rows}
    graph = {slug: [line["recipe"] for line in row["components"]] for slug, row in by_slug.items()}
    return [by_slug[slug] for slug in TopologicalSorter(graph).static_order()]


def _load(result: LoadResult, kind: str, row: dict[str, Any], loader) -> None:
    if row["reviewed"] is not True:
        result.add(kind, "skipped")
        return
    result.add(kind, loader(row))


# Field helpers


def _decimal(model: type[models.Model], name: str, value: Any) -> Decimal | None:
    """A YAML number as Decimal through str(), rounded to the column's places."""
    if value is None:
        return None
    places = model._meta.get_field(name).decimal_places
    return Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _upsert(model: type[models.Model], lookup: dict[str, Any], values: dict[str, Any]):
    """update_or_create, but leaves the row alone when nothing changed. Returns (row, outcome)."""
    row = model.objects.filter(**lookup).first()
    if row is None:
        return model.objects.create(**lookup, **values), "created"
    if all(getattr(row, name) == value for name, value in values.items()):
        return row, "unchanged"
    for name, value in values.items():
        setattr(row, name, value)
    row.save()
    return row, "updated"


# Record loaders. Each returns created, updated, or unchanged.


def _ingredient(row: dict[str, Any]) -> str:
    nutrients = row.get("nutrients") or {}
    portion = nutrients.get("portion") or {}
    values = {
        "name": row["name"],
        "aliases": row["aliases"],
        "category": row["category"],
        "unit_dimension": row["dimension"],
        "exclusion_tags": row["exclusion_tags"],
        "shoppable": row.get("shoppable", True),
        **{
            key: _decimal(Ingredient, key, nutrients.get(key))
            for key in ("kcal", "carbs_g", "protein_g", "fat_g")
        },
        "fdc_id": nutrients.get("fdc_id"),
        "fdc_data_type": nutrients.get("data_type", ""),
        "fdc_description": nutrients.get("fdc_description", ""),
        "portion_description": portion.get("description", ""),
        "portion_grams": _decimal(Ingredient, "portion_grams", portion.get("grams")),
        "portion_ml": _decimal(Ingredient, "portion_ml", portion.get("ml")),
        "provenance": row["provenance"],
        "reviewed": True,
    }
    return _upsert(Ingredient, {"owner": None, "slug": row["slug"]}, values)[1]


def _equipment(row: dict[str, Any]) -> str:
    values = {"name": row["name"], "provenance": row["provenance"], "reviewed": True}
    return _upsert(Equipment, {"slug": row["slug"]}, values)[1]


def _storage_rule(row: dict[str, Any]) -> str:
    values = {
        "food_type": row["food_type"],
        "fridge_days": row["fridge_days"],
        "freezer_days": row["freezer_days"],
        "reheat_note": row["reheat_note"],
        "reviewed": True,
    }
    rule, outcome = _upsert(StorageRule, {"slug": row["slug"]}, values)
    wanted = [(s["title"], s["url"], s["says"]) for s in row["sources"]]
    current = list(rule.sources.order_by("position", "id").values_list("title", "url", "says"))
    if wanted != current:
        rule.sources.all().delete()
        StorageSource.objects.bulk_create(
            StorageSource(rule=rule, position=i, title=t, url=u, says=s)
            for i, (t, u, s) in enumerate(wanted)
        )
        if outcome == "unchanged":
            outcome = "updated"
    return outcome


def _latest_shared(recipe: Recipe) -> RecipeVersion | None:
    return recipe.versions.filter(household__isnull=True).order_by("-number").first()


def _recipe(row: dict[str, Any]) -> str:
    provenance = row["provenance"]
    values = {
        "kind": row["kind"],
        "provenance_source": provenance["source"],
        "provenance_reference": provenance.get("reference") or provenance.get("url", ""),
        "provenance_author": provenance.get("author", ""),
        "provenance_notes": provenance.get("notes", ""),
        "reviewed": True,
    }
    recipe, outcome = _upsert(Recipe, {"owner": None, "slug": row["slug"]}, values)

    children = {
        line["recipe"]: _latest_shared(Recipe.objects.shared().get(slug=line["recipe"]))
        for line in row["components"]
    }
    content_hash = hash_content(_content(row, children))
    latest = _latest_shared(recipe)
    if latest is not None and latest.content_hash == content_hash:
        return outcome
    _create_version(recipe, row, children, content_hash)
    return "created" if outcome == "created" else "updated"


def _content(row: dict[str, Any], children: dict[str, RecipeVersion]) -> dict[str, Any]:
    """What a version holds. Provenance lives on Recipe, so it isn't part of the hash.

    Each component's version hash is included, so a changed component gives its parents a new
    version that points at it.
    """
    content = {k: v for k, v in row.items() if k not in ("reviewed", "provenance")}
    content["component_versions"] = {slug: v.content_hash for slug, v in children.items()}
    return content


def _create_version(
    recipe: Recipe,
    row: dict[str, Any],
    children: dict[str, RecipeVersion],
    content_hash: str,
) -> RecipeVersion:
    # Household edits share the number sequence, so count every version.
    last = recipe.versions.aggregate(n=Max("number"))["n"] or 0
    serving = row.get("serving_amount")
    version = RecipeVersion(
        recipe=recipe,
        household=None,
        number=last + 1,
        title=row["title"],
        summary=row["summary"],
        yield_amount=_decimal(RecipeVersion, "yield_amount", row["yield"]["amount"]),
        yield_unit=row["yield"]["unit"],
        serving_amount=_decimal(RecipeVersion, "serving_amount", serving and serving["amount"]),
        storage_rule=StorageRule.objects.get(slug=row["storage_rule"]),
        cuisine_tags=row["tags"]["cuisine"],
        category_tags=row["tags"]["category"],
        content_hash=content_hash,
    )
    version.full_clean()
    version.save()
    version.equipment.set(Equipment.objects.filter(slug__in=row["equipment"]))

    for position, line in enumerate(row["ingredients"]):
        item = RecipeIngredient(
            version=version,
            ingredient=Ingredient.objects.shared().get(slug=line["ingredient"]),
            position=position,
            amount=_decimal(RecipeIngredient, "amount", line["amount"]),
            unit=line["unit"],
        )
        item.full_clean()
        item.save()

    for position, line in enumerate(row["components"]):
        part = RecipeComponent(
            parent=version,
            child=children[line["recipe"]],
            position=position,
            amount=_decimal(RecipeComponent, "amount", line["amount"]),
            unit=line["unit"],
        )
        part.full_clean()
        part.save()

    steps: dict[str, PrepStep] = {}
    for position, step in enumerate(row["steps"]):
        steps[step["id"]] = PrepStep.objects.create(
            version=version,
            key=step["id"],
            position=position,
            text=step["text"],
            active_minutes=step["active_minutes"],
            hands_off_minutes=step["hands_off_minutes"],
        )
    for step in row["steps"]:
        if step["after"]:
            steps[step["id"]].after.set([steps[key] for key in step["after"]])
    version.seal()
    return version
