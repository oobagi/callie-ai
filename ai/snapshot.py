"""The request snapshot: everything a generation run knows about the household (docs/ai.md,
generation pipeline step 1).

`build_snapshot` freezes the request plus the household's facts at the time of the run: the
eaters and their portions, firm exclusions and soft preferences, planning goals, owned
equipment, cook days, Effort, coverage, and the prompt. Everything comes from the household
passed in, and every ID in the request is checked against it, so nothing from another household
can reach the snapshot. No model is called here.

Firm exclusions are free text from onboarding ("Peanuts", "Vegan", a custom "Cilantro"). Each
is resolved to catalog exclusion tags or to the household's visible ingredients, so the
shortlist can check them in Python against flattened ingredients. A firm entry that can't be
resolved stays in the snapshot as `unresolved`, so the model still sees it
(docs/onboarding.md#resolving-requirements).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import Q
from django.utils.text import slugify
from pydantic import BaseModel, ConfigDict

from accounts.models import Household
from accounts.onboarding import Goal, Level
from catalog.models import Equipment, ExclusionTag, Ingredient
from planning.models import MealSlot

from .requests import PlanRequest

Tag = ExclusionTag

# Allergen presets (accounts/forms.py ALLERGEN_PRESETS) and common names, by lowercase name.
ALLERGEN_TAGS: dict[str, tuple[str, ...]] = {
    "peanuts": (Tag.PEANUT,),
    "tree nuts": (Tag.TREE_NUT,),
    "nuts": (Tag.TREE_NUT, Tag.PEANUT),
    "shellfish": (Tag.CRUSTACEAN_SHELLFISH, Tag.MOLLUSC),
    "fish": (Tag.FISH,),
    "eggs": (Tag.EGG,),
    "milk": (Tag.MILK,),
    "dairy": (Tag.MILK,),
    "soy": (Tag.SOY,),
    "wheat": (Tag.WHEAT,),
    "sesame": (Tag.SESAME,),
    "gluten": (Tag.GLUTEN, Tag.WHEAT),
}

_ANIMAL_FLESH = (
    Tag.MEAT,
    Tag.PORK,
    Tag.BEEF,
    Tag.POULTRY,
    Tag.FISH,
    Tag.CRUSTACEAN_SHELLFISH,
    Tag.MOLLUSC,
)

# Firm diet presets (accounts/forms.py DIET_PRESETS). Low-carb has no tag, so a firm low-carb
# stays unresolved and goes to the model as text.
DIET_TAGS: dict[str, tuple[str, ...]] = {
    "vegetarian": _ANIMAL_FLESH,
    "vegan": (*_ANIMAL_FLESH, Tag.ANIMAL_PRODUCT, Tag.MILK, Tag.EGG),
    "pescatarian": (Tag.MEAT, Tag.PORK, Tag.BEEF, Tag.POULTRY),
    "halal": (Tag.PORK, Tag.ALCOHOL),
    "kosher": (Tag.PORK, Tag.CRUSTACEAN_SHELLFISH, Tag.MOLLUSC),
    "gluten-free": (Tag.GLUTEN, Tag.WHEAT),
    "dairy-free": (Tag.MILK,),
}

DEFAULT_EFFORT = Level.MEDIUM


class SnapshotError(ValueError):
    """The request names something that isn't in this household."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FirmExclusion(_Frozen):
    """One firm entry: an allergen or exclusion, or a firm diet.

    `members` lists the eaters it belongs to; empty means the whole household. `tags` and
    `ingredient_ids` are what the shortlist checks. `resolved` is False when neither matched.
    """

    name: str
    kind: str  # "allergen" or "diet"
    members: tuple[int, ...] = ()
    tags: tuple[str, ...] = ()
    ingredient_ids: tuple[int, ...] = ()

    @property
    def resolved(self) -> bool:
        return bool(self.tags or self.ingredient_ids)


class Member(_Frozen):
    """A requested eater. Preferences are soft; firm entries live in `firm_exclusions`."""

    id: int
    name: str
    portion_size: Decimal
    diet_preferences: tuple[str, ...] = ()
    dislikes: tuple[str, ...] = ()


class Preferences(_Frozen):
    """Soft household preferences. The model may override them per request."""

    diets: tuple[str, ...] = ()
    dislikes: tuple[str, ...] = ()
    cuisines: tuple[str, ...] = ()
    cuisine_notes: str = ""
    repeat_tolerance: Level | None = None
    leftovers: bool | None = None


class EquipmentItem(_Frozen):
    id: int
    name: str


class Coverage(_Frozen):
    """Which occasions the plan fills. `snacks_per_day` is 0 unless snacks were asked for."""

    days: int
    meals: tuple[MealSlot, ...]
    snacks_per_day: int = 0


class RequestSnapshot(_Frozen):
    """The frozen context for one generation run. JSON-ready with `model_dump(mode="json")`.

    - `cook_days` are relative plan days from the request. When the request leaves them empty,
      `cook_weekdays` carries the household's default cook days (0 is Monday).
    - `excluded_tags` and `excluded_ingredient_ids` are the union of every firm exclusion that
      applies to these eaters. The shortlist filters on them.
    """

    household_id: int
    members: tuple[Member, ...]
    firm_exclusions: tuple[FirmExclusion, ...]
    excluded_tags: tuple[str, ...]
    excluded_ingredient_ids: tuple[int, ...]
    preferences: Preferences
    goals: tuple[Goal, ...]
    equipment: tuple[EquipmentItem, ...]
    cook_days: tuple[int, ...]
    cook_weekdays: tuple[int, ...]
    effort: Level
    coverage: Coverage
    prompt: str = ""

    @property
    def unresolved(self) -> tuple[FirmExclusion, ...]:
        """Firm entries Python couldn't check. The model must still respect them."""
        return tuple(entry for entry in self.firm_exclusions if not entry.resolved)

    @property
    def equipment_ids(self) -> frozenset[int]:
        return frozenset(item.id for item in self.equipment)


def build_snapshot(household: Household, request: PlanRequest | dict[str, Any]) -> RequestSnapshot:
    """Freeze the request and the household's facts. Raises `SnapshotError` for an eater ID
    that isn't one of this household's members."""
    if not isinstance(request, PlanRequest):
        request = PlanRequest.model_validate(request)

    members = list(household.members.all())
    if request.eaters:
        known = {member.pk: member for member in members}
        missing = [pk for pk in request.eaters if pk not in known]
        if missing:
            raise SnapshotError("Some eaters aren't in this household.")
        eaters = [known[pk] for pk in request.eaters]
    else:
        eaters = members

    raw = _firm_entries(household, eaters)
    matches = _match_ingredients(household, [name for name, *_ in raw])
    firm = tuple(
        FirmExclusion(
            name=name,
            kind=kind,
            members=owners,
            tags=_tags_for(name, kind),
            ingredient_ids=() if _tags_for(name, kind) else matches.get(_key(name), ()),
        )
        for name, kind, owners in raw
    )

    equipment = Equipment.objects.filter(owners=household).order_by("name", "pk")
    return RequestSnapshot(
        household_id=household.pk,
        members=tuple(_member(member) for member in eaters),
        firm_exclusions=firm,
        excluded_tags=tuple(sorted({tag for entry in firm for tag in entry.tags})),
        excluded_ingredient_ids=tuple(
            sorted({pk for entry in firm for pk in entry.ingredient_ids})
        ),
        preferences=Preferences(
            diets=_names(entry for entry in household.diet or [] if not entry.get("firm")),
            dislikes=_names(household.dislikes or []),
            cuisines=_names(household.cuisines or []),
            cuisine_notes=household.cuisine_notes,
            repeat_tolerance=household.repeat_tolerance or None,
            leftovers=household.leftovers,
        ),
        goals=tuple(Goal(goal) for goal in household.goals or []),
        equipment=tuple(EquipmentItem(id=item.pk, name=item.name) for item in equipment),
        cook_days=tuple(request.cook_days),
        cook_weekdays=() if request.cook_days else tuple(sorted(household.cook_days or [])),
        effort=request.effort or household.effort or DEFAULT_EFFORT,
        coverage=Coverage(
            days=request.days,
            meals=tuple(request.meals),
            snacks_per_day=max(household.snacks, 1) if MealSlot.SNACK in request.meals else 0,
        ),
        prompt=request.prompt,
    )


def _member(member) -> Member:
    return Member(
        id=member.pk,
        name=member.name,
        portion_size=member.portion_size,
        diet_preferences=_names(entry for entry in member.diet or [] if not entry.get("firm")),
        dislikes=_names(member.dislikes or []),
    )


def _names(entries) -> tuple[str, ...]:
    """Entry names in order, once each (ignoring case). Entries are strings or {"name": ...}."""
    seen: dict[str, str] = {}
    for entry in entries:
        name = (entry if isinstance(entry, str) else entry.get("name", "")).strip()
        if name:
            seen.setdefault(name.casefold(), name)
    return tuple(seen.values())


def _firm_entries(household: Household, eaters) -> list[tuple[str, str, tuple[int, ...]]]:
    """(name, kind, members) for every firm entry that applies, household-wide ones first.

    The same name from several eaters becomes one entry listing them all; a household-wide
    entry covers everyone, so a member's copy of it adds nothing.
    """
    found: dict[tuple[str, str], tuple[str, list[int] | None]] = {}

    def add(entries, kind, member_id=None):
        for name in entries:
            key = (_key(name), kind)
            if key not in found:
                found[key] = (name, None if member_id is None else [member_id])
            elif member_id is not None and found[key][1] is not None:
                found[key][1].append(member_id)

    add(_names(household.allergens or []), "allergen")
    add(_names(e for e in household.diet or [] if e.get("firm")), "diet")
    for member in eaters:
        add(_names(member.allergens or []), "allergen", member.pk)
        add(_names(e for e in member.diet or [] if e.get("firm")), "diet", member.pk)
    return [(name, kind, tuple(owners or ())) for (_, kind), (name, owners) in found.items()]


def _key(name: str) -> str:
    return " ".join(name.casefold().split())


def _variants(name: str) -> list[str]:
    """The name, without a leading "no", and singular forms, to match tags and ingredients."""
    key = _key(name)
    for prefix in ("no ", "non-", "without "):
        if key.startswith(prefix):
            key = key.removeprefix(prefix)
    forms = [key]
    if key.endswith("es"):
        forms.append(key[:-2])
    if key.endswith("s"):
        forms.append(key[:-1])
    return forms


_TAG_NAMES = {
    **{_key(value): (value,) for value in ExclusionTag.values},
    **{_key(str(label)): (value,) for value, label in ExclusionTag.choices},
}


def _tags_for(name: str, kind: str) -> tuple[str, ...]:
    """Catalog exclusion tags a firm entry stands for, or () when none match."""
    table = DIET_TAGS if kind == "diet" else ALLERGEN_TAGS
    for form in _variants(name):
        tags = table.get(form) or ALLERGEN_TAGS.get(form) or _TAG_NAMES.get(form)
        if tags:
            return tuple(sorted(str(tag) for tag in tags))
    return ()


def _match_ingredients(household: Household, names: list[str]) -> dict[str, tuple[int, ...]]:
    """Ingredient IDs visible to the household whose name, slug, or alias matches each name.

    One query for all names. Keyed by `_key(name)`.
    """
    wanted = {_key(name): _variants(name) for name in names}
    forms = {form for variants in wanted.values() for form in variants}
    if not forms:
        return {}
    query = Q()
    for form in forms:
        query |= Q(name__iexact=form) | Q(slug=slugify(form))
    aliases = sorted(
        forms | {form.title() for form in forms} | {form.capitalize() for form in forms}
    )
    query |= Q(aliases__overlap=aliases)
    rows = (
        Ingredient.objects.visible_to(household)
        .filter(query)
        .values_list("pk", "name", "slug", "aliases")
    )

    keys_by_form: dict[str, set[int]] = {}
    for pk, name, slug, ingredient_aliases in rows:
        for label in (name, slug.replace("-", " "), *ingredient_aliases):
            keys_by_form.setdefault(_key(label), set()).add(pk)
    return {
        key: tuple(sorted(set().union(*(keys_by_form.get(form, set()) for form in variants))))
        for key, variants in wanted.items()
    }
