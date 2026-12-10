"""Validate the seed YAML in `seed/` and report every problem by file and slug.

Format and vocabularies: docs/recipes.md#seed-format.
"""

from __future__ import annotations

import re
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

import yaml

from catalog.models import AMOUNT, Ingredient

UNITS = ("g", "mL", "count")
DIMENSION_UNITS = {"mass": "g", "volume": "mL", "count": "count"}
NUTRIENT_BASIS = {"mass": "100 g", "volume": "100 mL", "count": "1 count"}
NUTRIENT_VALUES = ("kcal", "carbs_g", "protein_g", "fat_g")
DATA_TYPES = ("foundation", "sr_legacy")
KINDS = ("dish", "component", "snack")
RECIPE_SOURCES = ("original", "adapted")
MAX_COMPONENT_DEPTH = 4
CATEGORIES = (
    "produce",
    "meat-seafood",
    "dairy-eggs",
    "grains-pasta",
    "bakery",
    "canned-jarred",
    "condiments-sauces",
    "oils-vinegars",
    "spices-seasonings",
    "baking",
    "frozen",
    "other",
)
EXCLUSION_TAGS = (
    "milk",
    "egg",
    "fish",
    "crustacean-shellfish",
    "tree-nut",
    "peanut",
    "wheat",
    "soy",
    "sesame",
    "gluten",
    "mollusc",
    "meat",
    "pork",
    "beef",
    "poultry",
    "alcohol",
    "animal-product",
)

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TAG_RE = re.compile(r"^[a-z0-9]+(?:[ -][a-z0-9]+)*$")
PRICE_KEY_RE = re.compile(r"price|cost", re.IGNORECASE)
NUTRITION_KEYS = {"nutrients", "nutrition", "calories", *NUTRIENT_VALUES}

INGREDIENT_FIELDS = {
    "slug",
    "name",
    "aliases",
    "category",
    "dimension",
    "exclusion_tags",
    "provenance",
    "reviewed",
}
INGREDIENT_OPTIONAL = {"shoppable", "nutrients"}
EQUIPMENT_FIELDS = {"slug", "name", "provenance", "reviewed"}
STORAGE_FIELDS = {
    "slug",
    "food_type",
    "fridge_days",
    "freezer_days",
    "reheat_note",
    "sources",
    "reviewed",
}
RECIPE_FIELDS = {
    "slug",
    "title",
    "kind",
    "summary",
    "yield",
    "storage_rule",
    "equipment",
    "tags",
    "ingredients",
    "components",
    "steps",
    "provenance",
    "reviewed",
}
RECIPE_OPTIONAL = {"serving_amount"}
NUTRIENTS_FIELDS = {"fdc_id", "data_type", "fdc_description", "per", *NUTRIENT_VALUES}
STEP_FIELDS = {"id", "text", "active_minutes", "hands_off_minutes", "after"}


@dataclass(frozen=True)
class SeedError:
    """One problem: the file (relative to the seed dir), the record's slug, and what's wrong."""

    file: str
    slug: str | None
    message: str

    def __str__(self) -> str:
        where = f"{self.file} [{self.slug}]" if self.slug else self.file
        return f"{where}: {self.message}"


@dataclass
class _Record:
    kind: str
    file: str
    data: dict[str, Any]

    @property
    def slug(self) -> str | None:
        slug = self.data.get("slug")
        return slug if isinstance(slug, str) else None


def validate_seed(seed_dir: str | Path) -> list[SeedError]:
    """Check every seed file under `seed_dir`. An empty list means the seed is valid."""
    return _Validator(Path(seed_dir)).run()


def to_decimal(value: Any) -> Decimal | None:
    """A YAML number as Decimal through str(), or None if it isn't a finite number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = Decimal(str(value))
    return number if number.is_finite() else None


def is_positive_when_stored(value: Any, places: int) -> bool:
    """True if a YAML number is still above zero after rounding to the column's `places`.

    `load_seed` rounds before saving, so `0.0001` in a 3-place column would store as zero.
    """
    number = to_decimal(value)
    if number is None:
        return False
    return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) > 0


def _is_whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


class _Validator:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.errors: list[SeedError] = []
        self.records: dict[str, dict[str, _Record]] = {
            "ingredient": {},
            "equipment": {},
            "storage rule": {},
            "recipe": {},
        }

    def run(self) -> list[SeedError]:
        all_records: list[_Record] = []
        for name, key, kind in (
            ("ingredients.yaml", "ingredients", "ingredient"),
            ("equipment.yaml", "equipment", "equipment"),
            ("storage_rules.yaml", "storage_rules", "storage rule"),
        ):
            all_records += self._load_list(name, key, kind)
        recipes_dir = self.root / "recipes"
        if not recipes_dir.is_dir():
            self._error("recipes", None, "missing the recipes folder")
        else:
            for path in sorted(recipes_dir.glob("*.yaml")):
                all_records += self._load_recipe(path)

        for record in all_records:
            self._index(record)
        for record in all_records:
            self._check_record(record)
        self._check_component_graph()
        return self.errors

    # Loading

    def _error(self, file: str, slug: str | None, message: str) -> None:
        self.errors.append(SeedError(file, slug, message))

    def _read(self, path: Path) -> Any:
        file = path.relative_to(self.root).as_posix()
        if not path.is_file():
            self._error(file, None, "file is missing")
            return None
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            self._error(file, None, f"not valid YAML: {exc}")
            return None

    def _load_list(self, name: str, key: str, kind: str) -> list[_Record]:
        data = self._read(self.root / name)
        if data is None:
            return []
        if not isinstance(data, dict) or not isinstance(data.get(key), list):
            self._error(name, None, f"must be a mapping with a `{key}` list")
            return []
        for extra in sorted(set(data) - {key}):
            self._error(name, None, f"unknown top-level key `{extra}`")
        records = []
        for position, item in enumerate(data[key], start=1):
            if not isinstance(item, dict):
                self._error(name, None, f"{kind} #{position} must be a mapping")
                continue
            records.append(_Record(kind, name, item))
        return records

    def _load_recipe(self, path: Path) -> list[_Record]:
        data = self._read(path)
        file = path.relative_to(self.root).as_posix()
        if data is None:
            return []
        if not isinstance(data, dict):
            self._error(file, None, "a recipe file must be a mapping")
            return []
        record = _Record("recipe", file, data)
        if record.slug is not None and record.slug != path.stem:
            self._error(file, record.slug, f"file name must match the slug ({record.slug}.yaml)")
        return [record]

    def _index(self, record: _Record) -> None:
        slug = record.data.get("slug")
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            shown = f" `{slug}`" if slug is not None else ""
            self._error(
                record.file,
                None,
                f"{record.kind} slug{shown} must be lowercase letters, digits, and hyphens",
            )
            return
        seen = self.records[record.kind]
        if slug in seen:
            self._error(
                record.file,
                slug,
                f"duplicate {record.kind} slug (also in {seen[slug].file})",
            )
            return
        seen[slug] = record

    # Record checks

    def _check_record(self, record: _Record) -> None:
        check = {
            "ingredient": self._check_ingredient,
            "equipment": self._check_equipment,
            "storage rule": self._check_storage_rule,
            "recipe": self._check_recipe,
        }[record.kind]
        report = _Reporter(self, record)
        self._check_prices(report, record.data, "")
        if not isinstance(record.data.get("reviewed"), bool):
            report("`reviewed` must be true or false")
        check(record, report)

    def _check_prices(self, report: _Reporter, value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                where = f"{path}.{key}" if path else str(key)
                if PRICE_KEY_RE.search(str(key)):
                    report(f"price data is not allowed (`{where}`)")
                else:
                    self._check_prices(report, child, where)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._check_prices(report, child, f"{path}[{index}]")

    def _check_fields(
        self,
        report: _Reporter,
        data: dict[str, Any],
        required: AbstractSet[str],
        optional: AbstractSet[str] = frozenset(),
        label: str = "",
        skip: AbstractSet[str] = frozenset(),
    ) -> None:
        prefix = f"{label}: " if label else ""
        for missing in sorted(required - set(data)):
            report(f"{prefix}missing `{missing}`")
        for extra in sorted(set(data) - required - optional - skip):
            if not PRICE_KEY_RE.search(str(extra)):
                report(f"{prefix}unknown field `{extra}`")

    def _check_provenance(self, report: _Reporter, data: dict[str, Any], recipe: bool) -> None:
        provenance = data.get("provenance")
        if "provenance" not in data:
            return
        if not isinstance(provenance, dict) or not _is_text(provenance.get("source")):
            report("`provenance` needs a `source`")
            return
        if not recipe:
            return
        source = provenance["source"]
        if source not in RECIPE_SOURCES:
            report(f"provenance source `{source}` must be original or adapted")
        elif source == "adapted":
            for key in ("reference", "notes"):
                if not _is_text(provenance.get(key)):
                    report(f"adapted provenance needs `{key}`")

    def _check_ingredient(self, record: _Record, report: _Reporter) -> None:
        data = record.data
        self._check_fields(report, data, INGREDIENT_FIELDS, INGREDIENT_OPTIONAL)
        self._check_provenance(report, data, recipe=False)
        if "name" in data and not _is_text(data["name"]):
            report("`name` must be text")
        aliases = data.get("aliases")
        if "aliases" in data and (
            not isinstance(aliases, list) or not all(_is_text(a) for a in aliases)
        ):
            report("`aliases` must be a list of text")
        if "category" in data and data["category"] not in CATEGORIES:
            report(f"unknown category `{data['category']}`")
        dimension = data.get("dimension")
        if "dimension" in data and dimension not in DIMENSION_UNITS:
            report(f"unknown dimension `{dimension}` (use mass, volume, or count)")
        tags = data.get("exclusion_tags")
        if "exclusion_tags" in data:
            if not isinstance(tags, list):
                report("`exclusion_tags` must be a list")
            else:
                for tag in tags:
                    if tag not in EXCLUSION_TAGS:
                        report(f"unknown exclusion tag `{tag}`")
        if "shoppable" in data and not isinstance(data["shoppable"], bool):
            report("`shoppable` must be true or false")
        if data.get("nutrients") is not None:
            self._check_nutrients(report, data["nutrients"], dimension)

    def _check_nutrients(self, report: _Reporter, nutrients: Any, dimension: Any) -> None:
        if not isinstance(nutrients, dict):
            report("`nutrients` must be a mapping")
            return
        fdc_id = nutrients.get("fdc_id")
        if not _is_whole(fdc_id) or fdc_id <= 0:
            report("nutrient values need an FDC ID (`nutrients.fdc_id`)")
        if nutrients.get("data_type") not in DATA_TYPES:
            report("`nutrients.data_type` must be foundation or sr_legacy")
        if not _is_text(nutrients.get("fdc_description")):
            report("`nutrients.fdc_description` is missing")
        per = nutrients.get("per")
        expected = NUTRIENT_BASIS.get(dimension) if isinstance(dimension, str) else None
        if per not in NUTRIENT_BASIS.values():
            report(f"`nutrients.per` `{per}` must be 100 g, 100 mL, or 1 count")
        elif expected and per != expected:
            report(f"`nutrients.per` must be `{expected}` for a {dimension} ingredient")
        for key in NUTRIENT_VALUES:
            number = to_decimal(nutrients.get(key))
            if number is None or number < 0:
                report(f"`nutrients.{key}` must be a non-negative number")
        needs_portion = per in ("100 mL", "1 count")
        allowed = NUTRIENTS_FIELDS | {"portion"}
        for extra in sorted(set(nutrients) - allowed):
            if not PRICE_KEY_RE.search(str(extra)):
                report(f"unknown field `nutrients.{extra}`")
        if needs_portion:
            self._check_portion(report, nutrients.get("portion"), per)

    def _check_portion(self, report: _Reporter, portion: Any, per: str) -> None:
        if not isinstance(portion, dict):
            report(f"a `{per}` basis needs `nutrients.portion` (FDC portion weight)")
            return
        if not _is_text(portion.get("description")):
            report("`nutrients.portion.description` is missing")
        grams_places = Ingredient._meta.get_field("portion_grams").decimal_places
        if not is_positive_when_stored(portion.get("grams"), grams_places):
            report(
                "`nutrients.portion.grams` must be a positive number "
                f"(at least {10**-grams_places:.{grams_places}f} after rounding)"
            )
        if per == "100 mL":
            ml_places = Ingredient._meta.get_field("portion_ml").decimal_places
            if not is_positive_when_stored(portion.get("ml"), ml_places):
                report(
                    "`nutrients.portion.ml` must be a positive number "
                    f"(at least {10**-ml_places:.{ml_places}f} after rounding)"
                )

    def _check_equipment(self, record: _Record, report: _Reporter) -> None:
        self._check_fields(report, record.data, EQUIPMENT_FIELDS)
        self._check_provenance(report, record.data, recipe=False)
        if "name" in record.data and not _is_text(record.data["name"]):
            report("`name` must be text")

    def _check_storage_rule(self, record: _Record, report: _Reporter) -> None:
        data = record.data
        self._check_fields(report, data, STORAGE_FIELDS)
        for key in ("food_type", "reheat_note"):
            if key in data and not _is_text(data[key]):
                report(f"`{key}` must be text")
        if "fridge_days" in data and (
            not _is_whole(data["fridge_days"]) or data["fridge_days"] <= 0
        ):
            report("`fridge_days` must be a positive whole number")
        freezer = data.get("freezer_days")
        if (
            "freezer_days" in data
            and freezer is not None
            and (not _is_whole(freezer) or freezer <= 0)
        ):
            report("`freezer_days` must be a positive whole number or null")
        sources = data.get("sources")
        if "sources" in data:
            if not isinstance(sources, list) or not sources:
                report("`sources` needs at least one source")
            else:
                for position, source in enumerate(sources, start=1):
                    if not isinstance(source, dict) or not all(
                        _is_text(source.get(k)) for k in ("title", "url", "says")
                    ):
                        report(f"source #{position} needs `title`, `url`, and `says`")

    def _check_recipe(self, record: _Record, report: _Reporter) -> None:
        data = record.data
        nutrition = sorted(NUTRITION_KEYS & set(data))
        for key in nutrition:
            report(f"recipes can't carry nutrition (`{key}`)")
        self._check_fields(report, data, RECIPE_FIELDS, RECIPE_OPTIONAL, skip=set(nutrition))
        self._check_provenance(report, data, recipe=True)
        for key in ("title", "summary"):
            if key in data and not _is_text(data[key]):
                report(f"`{key}` must be text")

        kind = data.get("kind")
        if "kind" in data and kind not in KINDS:
            report(f"unknown kind `{kind}` (use dish, component, or snack)")
        self._check_yield(report, data, kind)
        if "storage_rule" in data:
            self._check_ref(report, record, "storage rule", data["storage_rule"], "storage_rule")
        equipment = data.get("equipment")
        if "equipment" in data:
            if not isinstance(equipment, list):
                report("`equipment` must be a list of slugs")
            else:
                for slug in equipment:
                    self._check_ref(report, record, "equipment", slug, "equipment")
        self._check_tags(report, data.get("tags"))
        self._check_ingredient_lines(report, record)
        self._check_component_lines(report, record)
        self._check_steps(report, data.get("steps"))

    def _check_yield(self, report: _Reporter, data: dict[str, Any], kind: Any) -> str | None:
        unit = None
        if "yield" in data:
            unit = _check_quantity(report, "yield", data["yield"])
            if unit and kind in ("dish", "snack") and unit != "count":
                report(f"a {kind} yields servings, so `yield.unit` must be count")
        if kind == "component":
            if "serving_amount" not in data:
                report("a component needs `serving_amount`")
            else:
                serving_unit = _check_quantity(report, "serving_amount", data["serving_amount"])
                if serving_unit and unit and serving_unit != unit:
                    report(f"`serving_amount.unit` must equal `yield.unit` ({unit})")
        elif "serving_amount" in data and kind in KINDS:
            report("`serving_amount` is only for components")
        return unit

    def _check_tags(self, report: _Reporter, tags: Any) -> None:
        if tags is None:
            return
        if not isinstance(tags, dict):
            report("`tags` must have `cuisine` and `category` lists")
            return
        for key in sorted(set(tags) - {"cuisine", "category"}):
            report(f"unknown tag group `tags.{key}` (allergen and diet tags come from ingredients)")
        for key in ("cuisine", "category"):
            values = tags.get(key)
            if not isinstance(values, list) or not all(
                isinstance(v, str) and TAG_RE.match(v) for v in values
            ):
                report(f"`tags.{key}` must be a list of lowercase words")

    def _check_ref(
        self, report: _Reporter, record: _Record, kind: str, slug: Any, field: str
    ) -> _Record | None:
        target = self.records[kind].get(slug) if isinstance(slug, str) else None
        if target is None:
            report(f"`{field}` points to unknown {kind} `{slug}`")
            return None
        if record.data.get("reviewed") is True and target.data.get("reviewed") is not True:
            report(f"a reviewed recipe can't use unreviewed {kind} `{slug}`")
        return target

    def _check_ingredient_lines(self, report: _Reporter, record: _Record) -> None:
        lines = record.data.get("ingredients")
        if "ingredients" not in record.data:
            return
        if not isinstance(lines, list):
            report("`ingredients` must be a list")
            return
        for position, line in enumerate(lines, start=1):
            label = f"ingredient line #{position}"
            if not isinstance(line, dict):
                report(f"{label} must be a mapping")
                continue
            label = f"ingredient line `{line.get('ingredient')}`"
            for key in sorted(NUTRITION_KEYS & set(line)):
                report(f"{label}: recipes can't carry nutrition (`{key}`)")
            self._check_fields(
                report,
                line,
                {"ingredient", "amount", "unit"},
                label=label,
                skip=NUTRITION_KEYS,
            )
            unit = _check_quantity(report, label, line)
            target = self._check_ref(
                report, record, "ingredient", line.get("ingredient"), "ingredient"
            )
            if target is None or unit is None:
                continue
            expected = DIMENSION_UNITS.get(target.data.get("dimension"))
            if expected and unit != expected:
                report(f"{label}: unit `{unit}` must match the ingredient's unit `{expected}`")

    def _check_component_lines(self, report: _Reporter, record: _Record) -> None:
        lines = record.data.get("components")
        if "components" not in record.data:
            return
        if not isinstance(lines, list):
            report("`components` must be a list")
            return
        for position, line in enumerate(lines, start=1):
            if not isinstance(line, dict):
                report(f"component line #{position} must be a mapping")
                continue
            label = f"component line `{line.get('recipe')}`"
            self._check_fields(report, line, {"recipe", "amount", "unit"}, label=label)
            unit = _check_quantity(report, label, line)
            target = self._check_ref(report, record, "recipe", line.get("recipe"), "recipe")
            if target is None:
                continue
            if target.data.get("kind") != "component":
                report(f"{label}: `{target.slug}` is a {target.data.get('kind')}, not a component")
                continue
            child_yield = target.data.get("yield")
            child_unit = child_yield.get("unit") if isinstance(child_yield, dict) else None
            if unit and child_unit in UNITS and unit != child_unit:
                report(
                    f"{label}: unit `{unit}` must match the component's yield unit `{child_unit}`"
                )

    def _check_steps(self, report: _Reporter, steps: Any) -> None:
        if steps is None:
            return
        if not isinstance(steps, list):
            report("`steps` must be a list")
            return
        ids = {s.get("id") for s in steps if isinstance(s, dict)}
        order: dict[str, int] = {}
        graph: dict[str, list[str]] = {}
        for position, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                report(f"step #{position} must be a mapping")
                continue
            step_id = step.get("id")
            label = f"step `{step_id}`" if _is_text(step_id) else f"step #{position}"
            self._check_fields(report, step, STEP_FIELDS, label=label)
            if not _is_text(step_id):
                report(f"{label} needs an `id`")
            elif step_id in order:
                report(f"{label}: duplicate step id")
            else:
                order[step_id] = position
                graph[step_id] = []
            if "text" in step and not _is_text(step["text"]):
                report(f"{label}: `text` must be text")
            for key in ("active_minutes", "hands_off_minutes"):
                if key in step and (not _is_whole(step[key]) or step[key] < 0):
                    report(f"{label}: `{key}` must be a whole number, 0 or more")
            after = step.get("after", [])
            if not isinstance(after, list):
                report(f"{label}: `after` must be a list of step ids")
                continue
            for dep in after:
                if not isinstance(dep, str) or dep not in ids:
                    report(f"{label}: `after` points to unknown step `{dep}`")
                    continue
                if _is_text(step_id) and step_id in graph:
                    graph[step_id].append(dep)
        sorter = TopologicalSorter(graph)
        try:
            tuple(sorter.static_order())
        except CycleError as exc:
            report(f"step dependencies form a cycle: {' -> '.join(exc.args[1])}")
            return
        for step_id, deps in graph.items():
            for dep in deps:
                if order.get(dep, 0) > order[step_id]:
                    report(f"step `{step_id}`: `after` must list earlier steps, not `{dep}`")

    # Cross-record checks

    def _component_children(self, record: _Record) -> list[str]:
        lines = record.data.get("components")
        if not isinstance(lines, list):
            return []
        recipes = self.records["recipe"]
        return [
            line["recipe"]
            for line in lines
            if isinstance(line, dict)
            and isinstance(line.get("recipe"), str)
            and line["recipe"] in recipes
        ]

    def _check_component_graph(self) -> None:
        recipes = self.records["recipe"]
        graph = {slug: self._component_children(record) for slug, record in recipes.items()}
        try:
            order = tuple(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            cycle = exc.args[1]
            first = recipes[cycle[0]]
            self.errors.append(
                SeedError(first.file, first.slug, f"component cycle: {' -> '.join(cycle)}")
            )
            return
        depth: dict[str, int] = {}
        for slug in order:
            children = graph[slug]
            depth[slug] = 1 + max(depth[c] for c in children) if children else 0
            if depth[slug] == MAX_COMPONENT_DEPTH + 1:
                record = recipes[slug]
                self.errors.append(
                    SeedError(
                        record.file,
                        slug,
                        f"components nest more than {MAX_COMPONENT_DEPTH} levels deep",
                    )
                )


class _Reporter:
    """Adds errors for one record."""

    def __init__(self, validator: _Validator, record: _Record) -> None:
        self.validator = validator
        self.record = record

    def __call__(self, message: str) -> None:
        self.validator._error(self.record.file, self.record.slug, message)


def _check_quantity(report: _Reporter, label: str, value: Any) -> str | None:
    """Check an `{amount, unit}` pair. Returns the unit if it's a known one."""
    if not isinstance(value, dict):
        report(f"{label} must be an amount and unit")
        return None
    places = AMOUNT["decimal_places"]
    if not is_positive_when_stored(value.get("amount"), places):
        report(
            f"{label}: amount must be a positive number "
            f"(at least {10**-places:.{places}f} after rounding)"
        )
    unit = value.get("unit")
    if unit not in UNITS:
        report(f"{label}: unknown unit `{unit}` (use g, mL, or count)")
        return None
    return unit
