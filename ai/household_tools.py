"""Callie's household tools (#31b, docs/ai.md#tools): portion sizes, preferences, cook days,
equipment, and diets and allergies. They act now; removing a diet or allergy asks first, since
plans stop being checked against it.

Every change is validated with onboarding's own shapes, so a tool can't store what onboarding
couldn't. Read the household with `read_household`.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from django.db import transaction
from pydantic import Field
from pydantic_ai import RunContext

from accounts.models import Household, HouseholdMember
from accounts.onboarding import DietEntry, Exclusion, Level
from catalog.models import Equipment, OwnedEquipment
from planning.models import MealSlot
from planning.services.edits import EditError

from .tools import (
    INVALID,
    CallieDeps,
    Refusal,
    Step,
    ask,
    asks_first,
    callie_tools,
    reads,
    service,
)

MAX_ENTRIES = 30
CHANGED = ["household"]

Who = Annotated[
    int | None, Field(description="A member ID from read_household, or null for everyone.")
]


def _locked(household: Household) -> Household:
    return Household.objects.select_for_update().get(pk=household.pk)


def _member(household: Household, member_id: int) -> HouseholdMember:
    return HouseholdMember.objects.select_for_update().get(pk=member_id, household=household)


def _holder(household: Household, member_id: int | None):
    """The row whose diet and allergens change: a member, or the household."""
    return _locked(household) if member_id is None else _member(household, member_id)


def _who(holder) -> str:
    return "the household" if isinstance(holder, Household) else holder.name


def _same(a: str, b: str) -> bool:
    return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


@reads(callie_tools)
async def list_equipment(ctx: RunContext[CallieDeps]) -> Step:
    """All equipment Callie knows, with IDs, and whether the household has each."""

    def read():
        owned = set(
            OwnedEquipment.objects.filter(household=ctx.deps.household).values_list(
                "equipment_id", flat=True
            )
        )
        return {
            "equipment": [
                {"equipment_id": pk, "name": name, "owned": pk in owned}
                for pk, name in Equipment.objects.order_by("name").values_list("pk", "name")[:80]
            ]
        }

    return Step(summary="Read the equipment list", data=await service(read))


@callie_tools.tool
async def set_portion_size(
    ctx: RunContext[CallieDeps],
    member_id: int,
    portion_size: Annotated[float, Field(description="1 is a standard portion; 1.5 is bigger.")],
) -> Step:
    """Change how much one member eats. Plan servings follow it."""

    def change():
        with transaction.atomic():
            member = _member(ctx.deps.household, member_id)
            try:
                size = Decimal(str(portion_size)).quantize(Decimal("0.01"))
            except InvalidOperation:
                raise EditError("Give a portion size like 1 or 1.5.") from None
            if not Decimal("0.25") <= size <= Decimal(4):
                raise EditError("Pick a portion size from 0.25 to 4.")
            member.portion_size = size
            member.save(update_fields=["portion_size"])
            return member.name, size

    name, size = await service(change)
    return Step(
        summary=f"Set {name}'s portion size to {size.normalize():f}",
        changed=CHANGED,
        data={"member_id": member_id, "portion_size": float(size)},
    )


@callie_tools.tool
async def set_cook_days(
    ctx: RunContext[CallieDeps],
    weekdays: Annotated[
        list[Annotated[int, Field(ge=0, le=6)]],
        Field(min_length=1, max_length=7, description="0 is Monday, 6 is Sunday."),
    ],
) -> Step:
    """Set the household's usual cook days for new plans."""
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    days = sorted(set(weekdays))

    def change():
        with transaction.atomic():
            household = _locked(ctx.deps.household)
            household.cook_days = days
            household.save(update_fields=["cook_days"])

    await service(change)
    return Step(
        summary=f"Set cook days to {', '.join(names[day] for day in days)}",
        changed=CHANGED,
        data={"cook_days": days},
    )


@callie_tools.tool
async def update_preferences(
    ctx: RunContext[CallieDeps],
    meals: Annotated[list[MealSlot] | None, Field(description="Meals to plan.")] = None,
    snacks: Annotated[int | None, Field(ge=0, le=3)] = None,
    effort: Level | None = None,
    repeat_tolerance: Level | None = None,
    cuisines: Annotated[list[str] | None, Field(max_length=MAX_ENTRIES)] = None,
    dislikes: Annotated[
        list[str] | None,
        Field(max_length=MAX_ENTRIES, description="The household's whole dislike list."),
    ] = None,
) -> Step:
    """Change soft preferences for new plans. Only the fields you give change; a list replaces
    the old one."""
    given = {
        key: value
        for key, value in {
            "meals": meals,
            "snacks": snacks,
            "effort": effort,
            "repeat_tolerance": repeat_tolerance,
            "cuisines": cuisines,
            "dislikes": dislikes,
        }.items()
        if value is not None
    }
    if not given:
        raise Refusal(INVALID, "Give at least one preference to change.")

    def change():
        values = dict(given)
        if "meals" in values:
            if not values["meals"]:
                raise EditError("Plan at least one meal.")
            values["meals"] = [MealSlot(slot).value for slot in dict.fromkeys(values["meals"])]
        for key in ("effort", "repeat_tolerance"):
            if key in values:
                values[key] = Level(values[key]).value
        for key in ("cuisines", "dislikes"):
            if key in values:
                words = [" ".join(word.split())[:80] for word in values[key]]
                values[key] = list(dict.fromkeys(word for word in words if word))
        with transaction.atomic():
            household = _locked(ctx.deps.household)
            for key, value in values.items():
                setattr(household, key, value)
            household.full_clean(exclude=["owner"])
            household.save(update_fields=list(values))
        return values

    values = await service(change)
    return Step(
        summary=f"Updated {', '.join(key.replace('_', ' ') for key in values)}",
        changed=CHANGED,
        data=values,
    )


@callie_tools.tool
async def set_equipment(
    ctx: RunContext[CallieDeps],
    add_ids: Annotated[list[int], Field(max_length=40)] = [],  # noqa: B006
    remove_ids: Annotated[list[int], Field(max_length=40)] = [],  # noqa: B006
) -> Step:
    """Mark equipment the household has (`add_ids`) or doesn't (`remove_ids`). IDs come from
    list_equipment."""

    def change():
        found = Equipment.objects.in_bulk([*add_ids, *remove_ids])
        missing = sorted({*add_ids, *remove_ids} - set(found))
        if missing:
            raise Equipment.DoesNotExist(f"Unknown equipment: {missing}")
        household = ctx.deps.household
        with transaction.atomic():
            for pk in add_ids:
                OwnedEquipment.objects.get_or_create(household=household, equipment_id=pk)
            OwnedEquipment.objects.filter(household=household, equipment_id__in=remove_ids).delete()
        return [found[pk].name for pk in add_ids], [found[pk].name for pk in remove_ids]

    added, removed = await service(change)
    parts = [f"added {', '.join(added)}"] if added else []
    parts += [f"removed {', '.join(removed)}"] if removed else []
    return Step(
        summary=f"Equipment: {'; '.join(parts) or 'no change'}",
        changed=CHANGED,
        data={"added": added, "removed": removed},
    )


@callie_tools.tool
async def add_exclusion(
    ctx: RunContext[CallieDeps],
    name: Annotated[str, Field(description='Like "Peanuts", "Vegetarian", or "Gluten free".')],
    kind: Literal["allergy", "diet"],
    member_id: Who = None,
    firm: Annotated[bool, Field(description="Diets only: true if it must never be broken.")] = True,
) -> Step:
    """Add an allergy (always firm) or a diet for one member or the whole household. Plans are
    checked against firm ones."""

    def change():
        with transaction.atomic():
            holder = _holder(ctx.deps.household, member_id)
            field = "allergens" if kind == "allergy" else "diet"
            entries = list(getattr(holder, field) or [])
            if any(_same(entry["name"], name) for entry in entries):
                raise EditError(f"{_who(holder)} already has {name}.")
            if len(entries) >= MAX_ENTRIES:
                raise EditError("That list is full.")
            if kind == "allergy":
                entry = Exclusion(name=name, custom=True)
            else:
                entry = DietEntry(name=name, firm=firm, custom=True)
            entries.append(entry.model_dump(mode="json"))
            setattr(holder, field, entries)
            holder.save(update_fields=[field])
            return _who(holder), entry.name

    who, label = await service(change)
    what = "allergy" if kind == "allergy" else ("firm diet" if firm else "diet")
    return Step(
        summary=f"Added {label} ({what}) for {who}",
        changed=["household", "plan"],
        data={"who": who, "name": label, "kind": kind},
    )


@asks_first(callie_tools)
async def remove_exclusion(
    ctx: RunContext[CallieDeps],
    name: str,
    kind: Literal["allergy", "diet"],
    member_id: Who = None,
) -> Step:
    """Remove an allergy or a diet from one member or the household. Plans stop being checked
    against it, so the user confirms first."""
    field = "allergens" if kind == "allergy" else "diet"

    def find():
        with transaction.atomic():
            holder = _holder(ctx.deps.household, member_id)
            entries = getattr(holder, field) or []
            match = next((entry for entry in entries if _same(entry["name"], name)), None)
            if match is None:
                raise EditError(f"{_who(holder)} has no {kind} named {name}.")
            return _who(holder), match["name"]

    who, label = await service(find)
    ask(ctx, f"Remove {label} from {who}'s {'allergies' if kind == 'allergy' else 'diets'}?")

    def change():
        with transaction.atomic():
            holder = _holder(ctx.deps.household, member_id)
            entries = getattr(holder, field) or []
            setattr(holder, field, [e for e in entries if not _same(e["name"], label)])
            holder.save(update_fields=[field])

    await service(change)
    return Step(
        summary=f"Removed {label} from {who}",
        changed=["household", "plan"],
        data={"who": who, "name": label, "kind": kind},
    )
