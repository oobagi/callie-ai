"""Request snapshot (#28): household facts frozen for a generation run, scoped to one household."""

from decimal import Decimal

import pytest

from accounts.models import HouseholdMember
from ai.requests import PlanRequest
from ai.snapshot import RequestSnapshot, SnapshotError, build_snapshot
from catalog.models import Equipment, Ingredient, OwnedEquipment

from .conftest import make_household

pytestmark = pytest.mark.django_db


def member(household, name, *, portion="1", allergens=None, diet=None, dislikes=None, pos=0):
    return HouseholdMember.objects.create(
        household=household,
        name=name,
        portion_size=Decimal(portion),
        is_owner=pos == 0,
        position=pos,
        allergens=[{"name": a, "custom": False} for a in allergens or []],
        diet=diet,
        dislikes=dislikes,
    )


def ingredient(slug, *, owner=None, name=None, aliases=()):
    return Ingredient.objects.create(
        owner=owner,
        slug=slug,
        name=name or slug.replace("-", " ").title(),
        aliases=list(aliases),
        category="other",
        unit_dimension="mass",
    )


@pytest.fixture
def setup(home):
    home.goals = ["save_time", "reduce_waste"]
    home.allergens = [{"name": "Peanuts", "custom": False}]
    home.diet = [
        {"name": "Vegetarian", "firm": True, "custom": False},
        {"name": "Low-carb", "firm": False, "custom": False},
    ]
    home.dislikes = ["Olives"]
    home.cuisines = ["Thai", "Mexican"]
    home.cook_days = [6, 2]
    home.effort = "low"
    home.snacks = 2
    home.save()
    ana = member(home, "Ana", portion="1.5", allergens=["Shellfish"], dislikes=["Beets"])
    ben = member(
        home,
        "Ben",
        pos=1,
        allergens=["Cilantro", "Nightshades"],
        diet=[{"name": "Halal", "firm": True, "custom": False}],
    )
    cara = member(home, "Cara", pos=2, allergens=["Sesame"])
    blender = Equipment.objects.create(slug="blender", name="Blender")
    Equipment.objects.create(slug="wok", name="Wok")
    OwnedEquipment.objects.create(household=home, equipment=blender)
    return home, ana, ben, cara, blender


def request(**fields):
    return PlanRequest(**{"days": 3, "meals": ["dinner"], **fields})


def test_snapshot_has_household_facts(setup):
    home, ana, ben, cara, blender = setup

    snap = build_snapshot(home, request(meals=["lunch", "snack"], prompt="Lots of soup"))

    assert snap.household_id == home.pk
    assert [m.id for m in snap.members] == [ana.pk, ben.pk, cara.pk]
    assert snap.members[0].portion_size == Decimal("1.5")
    assert snap.members[0].dislikes == ("Beets",)
    assert snap.goals == ("save_time", "reduce_waste")
    assert [(e.id, e.name) for e in snap.equipment] == [(blender.pk, "Blender")]
    assert snap.cook_days == ()
    assert snap.cook_weekdays == (2, 6)
    assert snap.effort == "low"
    assert snap.coverage.days == 3
    assert snap.coverage.meals == ("lunch", "snack")
    assert snap.coverage.snacks_per_day == 2
    assert snap.preferences.diets == ("Low-carb",)
    assert snap.preferences.dislikes == ("Olives",)
    assert snap.preferences.cuisines == ("Thai", "Mexican")
    assert snap.prompt == "Lots of soup"


def test_request_values_win(setup):
    home, *_ = setup

    snap = build_snapshot(home, request(cook_days=[2, 0], effort="high"))

    assert snap.cook_days == (0, 2)
    assert snap.cook_weekdays == ()
    assert snap.effort == "high"
    assert snap.coverage.snacks_per_day == 0


def test_goals_always_present(home):
    member(home, "Solo")

    snap = build_snapshot(home, request())

    assert snap.goals == ()
    assert snap.effort == "medium"
    assert snap.firm_exclusions == ()
    assert "goals" in snap.model_dump(mode="json")


def test_firm_exclusions_resolve_to_tags(setup):
    home, ana, ben, cara, _ = setup

    snap = build_snapshot(home, request())
    by_name = {entry.name: entry for entry in snap.firm_exclusions}

    assert by_name["Peanuts"].tags == ("peanut",)
    assert by_name["Peanuts"].members == ()
    assert by_name["Vegetarian"].tags == (
        "beef",
        "crustacean-shellfish",
        "fish",
        "meat",
        "mollusc",
        "pork",
        "poultry",
    )
    assert by_name["Shellfish"].tags == ("crustacean-shellfish", "mollusc")
    assert by_name["Shellfish"].members == (ana.pk,)
    assert by_name["Halal"].tags == ("alcohol", "pork")
    assert by_name["Halal"].members == (ben.pk,)
    assert "Low-carb" not in by_name  # soft, so a preference
    assert set(snap.excluded_tags) >= {"peanut", "sesame", "alcohol", "mollusc"}


def test_custom_exclusion_matches_visible_ingredients(setup):
    home, *_ = setup
    cilantro = ingredient("cilantro", aliases=["Coriander leaves"])
    mine = ingredient("cilantro-paste", owner=home, name="Cilantro")
    other = make_household("other")
    ingredient("cilantro", owner=other)

    snap = build_snapshot(home, request())
    by_name = {entry.name: entry for entry in snap.firm_exclusions}

    assert by_name["Cilantro"].ingredient_ids == tuple(sorted([cilantro.pk, mine.pk]))
    assert by_name["Cilantro"].resolved
    assert snap.excluded_ingredient_ids == tuple(sorted([cilantro.pk, mine.pk]))
    assert [entry.name for entry in snap.unresolved] == ["Nightshades"]


def test_alias_and_plural_match(home):
    member(home, "Solo", allergens=["Coriander leaves", "Olives"])
    cilantro = ingredient("cilantro", aliases=["Coriander leaves"])
    olive = ingredient("olive")

    snap = build_snapshot(home, request())

    assert set(snap.excluded_ingredient_ids) == {cilantro.pk, olive.pk}


def test_only_requested_eaters(setup):
    home, ana, ben, cara, _ = setup

    snap = build_snapshot(home, request(eaters=[cara.pk, ana.pk]))

    assert [m.id for m in snap.members] == [cara.pk, ana.pk]
    names = {entry.name for entry in snap.firm_exclusions}
    assert names == {"Peanuts", "Vegetarian", "Shellfish", "Sesame"}
    assert "alcohol" not in snap.excluded_tags  # Ben's halal doesn't apply


def test_same_exclusion_from_two_members_is_one_entry(home):
    a = member(home, "A", allergens=["Fish"])
    b = member(home, "B", pos=1, allergens=["fish"])

    snap = build_snapshot(home, request())

    assert [(e.name, e.members) for e in snap.firm_exclusions] == [("Fish", (a.pk, b.pk))]


def test_household_exclusion_covers_member_copy(home):
    home.allergens = [{"name": "Milk", "custom": False}]
    home.save()
    member(home, "A", allergens=["Milk"])

    snap = build_snapshot(home, request())

    assert [(e.name, e.members) for e in snap.firm_exclusions] == [("Milk", ())]


def test_other_households_eater_refused(setup, other):
    home, *_ = setup
    stranger = member(other, "Stranger", allergens=["Fish"])

    with pytest.raises(SnapshotError):
        build_snapshot(home, request(eaters=[stranger.pk]))


def test_other_households_equipment_not_listed(setup, other):
    home, *_ = setup
    wok = Equipment.objects.get(slug="wok")
    OwnedEquipment.objects.create(household=other, equipment=wok)

    snap = build_snapshot(home, request())

    assert wok.pk not in snap.equipment_ids


def test_accepts_dict_and_round_trips(setup):
    home, *_ = setup

    snap = build_snapshot(home, {"days": 2, "meals": ["dinner"], "prompt": "  quick  "})
    again = RequestSnapshot.model_validate(snap.model_dump(mode="json"))

    assert snap.prompt == "quick"
    assert again == snap
