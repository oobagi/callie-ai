"""Recipes pages and service (#34): scoping, private versions, favorites, display units."""

import datetime
import re
from decimal import Decimal

import pytest
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from accounts.models import Household
from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account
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
from catalog.services import recipes as service
from planning.models import Meal, MealPlan

pytestmark = pytest.mark.django_db
PASSWORD = "plum-kettle-49"


@pytest.fixture
def me(client):
    user = create_account(OnboardingAnswers(), "me@example.com", PASSWORD, name="Me")
    client.force_login(user)
    return _household(user)


@pytest.fixture
def them():
    user = create_account(OnboardingAnswers(), "them@example.com", PASSWORD, name="Them")
    return _household(user)


def _household(user):
    return Household.objects.get(owner=user)


@pytest.fixture
def rule():
    return StorageRule.objects.create(
        slug="cooked-grains", food_type="Cooked grains", fridge_days=4, freezer_days=60
    )


def ingredient(slug, dimension="mass", owner=None, **fields):
    return Ingredient.objects.create(
        slug=slug,
        name=fields.pop("name", slug.replace("-", " ").capitalize()),
        owner=owner,
        category="other",
        unit_dimension=dimension,
        **fields,
    )


def make_recipe(
    slug,
    rule,
    *,
    owner=None,
    title=None,
    lines=(),
    steps=(),
    kind="dish",
    yield_amount="4",
    yield_unit="count",
    serving=None,
    equipment=(),
    components=(),
):
    recipe = Recipe.objects.create(slug=slug, owner=owner, kind=kind, provenance_source="original")
    version = RecipeVersion.objects.create(
        recipe=recipe,
        household=owner,
        number=1,
        title=title or slug.replace("-", " ").title(),
        summary="A test recipe.",
        yield_amount=Decimal(yield_amount),
        yield_unit=yield_unit,
        serving_amount=Decimal(serving) if serving else None,
        storage_rule=rule,
        content_hash=hash_content(slug),
    )
    version.equipment.set(equipment)
    for position, (item, amount) in enumerate(lines):
        RecipeIngredient.objects.create(
            version=version,
            ingredient=item,
            position=position,
            amount=Decimal(amount),
            unit=item.unit,
        )
    for position, (child, amount) in enumerate(components):
        RecipeComponent.objects.create(
            parent=version,
            child=child,
            position=position,
            amount=Decimal(amount),
            unit=child.yield_unit,
        )
    for position, (text, active, hands_off) in enumerate(steps):
        PrepStep.objects.create(
            version=version,
            key=f"s{position}",
            position=position,
            text=text,
            active_minutes=active,
            hands_off_minutes=hands_off,
        )
    version.seal()
    return recipe, version


@pytest.fixture
def soba(rule):
    noodles = ingredient("soba-noodles")
    scallion = ingredient("green-onion", "count")
    oil = ingredient("sesame-oil", "volume")
    return make_recipe(
        "sesame-soba-noodles",
        rule,
        title="Sesame soba noodles",
        lines=[(noodles, "226.796"), (scallion, "4"), (oil, "30")],
        steps=[("Boil the noodles.", 5, 10), ("Toss with the dressing.", 5, 0)],
    )


def titles(response):
    return [card.version.title for card in response.context["cards"]]


# Scoping


def test_another_households_private_recipe_never_shows(client, me, them, rule, soba):
    make_recipe("secret-stew", rule, owner=them, title="Secret stew")
    mine, _ = make_recipe("my-salad", rule, owner=me, title="My salad")

    response = client.get(reverse("catalog:recipes"))
    assert titles(response) == ["My salad", "Sesame soba noodles"]
    assert "Secret stew" not in response.content.decode()

    search = client.get(reverse("catalog:recipes"), {"q": "secret"})
    assert titles(search) == []
    for show in service.Show.CHOICES:
        assert "Secret stew" not in titles(client.get(reverse("catalog:recipes"), {"show": show}))


def test_another_households_private_recipe_is_404(client, me, them, rule):
    theirs, _ = make_recipe("secret-stew", rule, owner=them, title="Secret stew")
    for name in ("catalog:recipe", "catalog:recipe_edit"):
        assert client.get(reverse(name, args=[theirs.pk])).status_code == 404
    assert client.post(reverse("catalog:recipe_favorite", args=[theirs.pk])).status_code == 404
    assert client.post(reverse("catalog:recipe_edit", args=[theirs.pk]), {}).status_code == 404
    assert not FavoriteRecipe.objects.exists()


def test_another_households_edit_of_a_seed_stays_theirs(client, me, them, soba):
    recipe, seed = soba
    service.create_private_version(
        them, seed, service.RecipeChanges(title="Their soba", ingredients=[], steps=[])
    )
    response = client.get(reverse("catalog:recipe", args=[recipe.pk]))
    assert response.context["version"] == seed
    assert titles(client.get(reverse("catalog:recipes"))) == ["Sesame soba noodles"]
    assert titles(client.get(reverse("catalog:recipes"), {"q": "their"})) == []
    assert titles(client.get(reverse("catalog:recipes"), {"show": "mine"})) == []


def test_visitors_go_to_login(client):
    response = client.get(reverse("catalog:recipes"))
    assert response.status_code == 302
    assert reverse("account_login") in response.url


# List, search, filters


def test_search_filters_and_quick_and_freezer_chips(client, me, rule, soba):
    no_freeze = StorageRule.objects.create(slug="salad", food_type="Salad", fridge_days=3)
    make_recipe("long-braise", no_freeze, title="Long braise", steps=[("Braise.", 10, 120)])

    assert titles(client.get(reverse("catalog:recipes"), {"q": "soba"})) == ["Sesame soba noodles"]
    assert titles(client.get(reverse("catalog:recipes"), {"show": "quick"})) == [
        "Sesame soba noodles"
    ]
    assert titles(client.get(reverse("catalog:recipes"), {"show": "freezes"})) == [
        "Sesame soba noodles"
    ]
    empty = client.get(reverse("catalog:recipes"), {"q": "zzz"})
    assert "No recipes match" in empty.content.decode()
    # A page empty state, centered under the header and filters (#236).
    assert 'class="state state--page"' in empty.content.decode()


def test_search_with_htmx_returns_only_results(client, me, soba):
    response = client.get(
        reverse("catalog:recipes"),
        {"q": "soba"},
        headers={"HX-Request": "true", "HX-Target": "recipe-results"},
    )
    body = response.content.decode()
    assert 'id="recipe-results"' in body
    assert "<html" not in body


def test_favorite_toggle(client, me, soba):
    recipe, _ = soba
    url = reverse("catalog:recipe_favorite", args=[recipe.pk])
    assert client.post(url).status_code == 302
    assert titles(client.get(reverse("catalog:recipes"), {"show": "favorites"})) == [
        "Sesame soba noodles"
    ]
    response = client.post(url, {"title": "Sesame soba noodles"}, headers={"HX-Request": "true"})
    assert 'aria-pressed="false"' in response.content.decode()
    assert not FavoriteRecipe.objects.exists()
    assert client.get(url).status_code == 405


def test_favorite_ignores_offsite_next(client, me, soba):
    recipe, _ = soba
    response = client.post(
        reverse("catalog:recipe_favorite", args=[recipe.pk]), {"next": "https://evil.example/"}
    )
    assert response.url == reverse("catalog:recipe", args=[recipe.pk])


def test_recipes_needing_missing_equipment_are_hidden_from_pickers(me, rule, soba):
    blender = Equipment.objects.create(slug="blender", name="Blender")
    make_recipe("smoothie", rule, title="Smoothie", equipment=[blender])
    picker = service.RecipeFilters(usable_only=True)

    assert [c.version.title for c in service.recipe_list(me, picker)] == ["Sesame soba noodles"]
    everything = service.recipe_list(me)
    assert [c.version.title for c in everything] == ["Sesame soba noodles", "Smoothie"]
    assert everything[1].missing_equipment == (blender,)

    OwnedEquipment.objects.create(household=me, equipment=blender)
    assert len(service.recipe_list(me, picker)) == 2


# Detail and display units


def test_detail_shows_amounts_in_metric_and_us(client, me, soba):
    recipe, _ = soba
    url = reverse("catalog:recipe", args=[recipe.pk])
    metric = client.get(url).content.decode()
    assert "57 g" in metric and "227 g" in metric  # per serving and batch
    assert "7.5 mL" in metric and "30 mL" in metric
    assert "Boil the noodles." in metric and "20 min" in metric and "10 min hands-off" in metric
    assert "4 days" in metric and "2 months" in metric

    me.units = "us"
    me.save()
    us = client.get(url).content.decode()
    assert "2 oz" in us and "8 oz" in us
    assert "1.5 tsp" in us and "2 tbsp" in us
    assert "57 g" not in us


def test_detail_shows_components_and_upcoming_meals(client, me, rule, soba):
    rice_grain = ingredient("rice")
    _, rice = make_recipe(
        "steamed-rice",
        rule,
        title="Steamed rice",
        kind="component",
        yield_amount="1000",
        yield_unit="g",
        serving="150",
        lines=[(rice_grain, "330")],
    )
    bowl, bowl_version = make_recipe(
        "rice-bowl", rule, title="Rice bowl", yield_amount="2", components=[(rice, "300")]
    )
    today = timezone.localdate()
    plan = MealPlan.objects.create(household=me, name="Weeknight bowls", start_date=today, days=3)
    Meal.objects.create(
        plan=plan, recipe_version=bowl_version, date=today + datetime.timedelta(1), slot="dinner"
    )
    body = client.get(reverse("catalog:recipe", args=[bowl.pk])).content.decode()
    assert "Steamed rice" in body and "150 g" in body and "300 g" in body
    assert "Weeknight bowls" in body

    component_page = client.get(reverse("catalog:recipe", args=[rice.recipe_id])).content.decode()
    assert "Batch (1 kg)" in component_page
    assert "50 g" in component_page  # one 150 g serving draws 49.5 g raw rice, shown as 50 g


# Editing


def edit_data(form_rows, steps, title="Sesame soba noodles", servings=4):
    data = {
        "title": title,
        "servings": servings,
        "ing-TOTAL_FORMS": len(form_rows),
        "ing-INITIAL_FORMS": len(form_rows),
        "step-TOTAL_FORMS": len(steps),
        "step-INITIAL_FORMS": len(steps),
    }
    for i, row in enumerate(form_rows):
        for key, value in row.items():
            data[f"ing-{i}-{key}"] = value
    for i, row in enumerate(steps):
        for key, value in row.items():
            data[f"step-{i}-{key}"] = value
    return data


def initial_post(response):
    """POST data from the edit page's own initial values."""
    ingredients = response.context["ingredients"]
    steps = response.context["steps"]
    keys = ("ingredient", "amount", "exact", "shown", "original")
    rows = [{key: form.initial[key] for key in keys} for form in ingredients]
    step_rows = [dict(form.initial) for form in steps]
    return rows, step_rows


def test_editing_a_seed_creates_a_private_version_and_leaves_the_seed(client, me, them, soba):
    recipe, seed = soba
    url = reverse("catalog:recipe_edit", args=[recipe.pk])
    rows, steps = initial_post(client.get(url))
    rows[2]["DELETE"] = "on"  # drop the sesame oil
    tofu = ingredient("tofu")
    rows.append({"ingredient": tofu.pk, "amount": "85 g"})
    steps.append({"text": "Add the tofu.", "active_minutes": 2, "hands_off_minutes": ""})
    data = edit_data(rows, steps, title="Soba with tofu", servings=2)
    data["ing-TOTAL_FORMS"] = len(rows)
    data["step-TOTAL_FORMS"] = len(steps)

    response = client.post(url, data)
    assert response.status_code == 302

    new = recipe.versions.get(household=me)
    assert new.sealed and new.number == 2 and new.title == "Soba with tofu"
    assert new.yield_amount == 2
    amounts = {line.ingredient.slug: line.amount for line in new.ingredients.all()}
    # Untouched rows keep their exact per-serving amount, scaled to the new batch of 2.
    assert amounts == {
        "soba-noodles": Decimal("113.398"),
        "green-onion": Decimal("2"),
        "tofu": Decimal("170"),
    }
    assert [s.text for s in new.steps.all()] == [
        "Boil the noodles.",
        "Toss with the dressing.",
        "Add the tofu.",
    ]

    seed.refresh_from_db()
    assert seed.title == "Sesame soba noodles" and seed.ingredients.count() == 3
    assert recipe.current_version_for(me) == new
    assert recipe.current_version_for(them) == seed
    assert client.get(reverse("catalog:recipe", args=[recipe.pk])).context["version"] == new


def test_saving_unchanged_keeps_exact_amounts(client, me, soba):
    recipe, seed = soba
    me.units = "us"
    me.save()
    url = reverse("catalog:recipe_edit", args=[recipe.pk])
    rows, steps = initial_post(client.get(url))
    assert client.post(url, edit_data(rows, steps)).status_code == 302
    new = recipe.versions.get(household=me)
    assert [line.amount for line in new.ingredients.all()] == [
        line.amount for line in seed.ingredients.all()
    ]


def test_edit_page_renders_every_hidden_line_field(client, me, soba):
    recipe, _ = soba
    page = client.get(reverse("catalog:recipe_edit", args=[recipe.pk])).content.decode()
    for name in ("exact", "shown", "original"):
        assert f'name="ing-0-{name}"' in page


def test_us_amounts_typed_in_the_edit_form(client, me, soba):
    recipe, _ = soba
    me.units = "us"
    me.save()
    url = reverse("catalog:recipe_edit", args=[recipe.pk])
    rows, steps = initial_post(client.get(url))
    rows[0].update(amount="3 oz", exact="", shown="")
    rows[2].update(amount="1/2 tbsp", exact="", shown="")
    assert client.post(url, edit_data(rows, steps)).status_code == 302
    new = recipe.versions.get(household=me)
    amounts = [line.amount for line in new.ingredients.all()]
    assert amounts[0] == Decimal("340.194")  # 3 oz x 4 servings
    assert amounts[2] == Decimal("29.574")  # 1/2 tbsp x 4


def test_bad_amount_keeps_the_form(client, me, soba):
    recipe, _ = soba
    url = reverse("catalog:recipe_edit", args=[recipe.pk])
    rows, steps = initial_post(client.get(url))
    rows[0].update(amount="lots", exact="", shown="")
    response = client.post(url, edit_data(rows, steps))
    assert response.status_code == 200
    assert "Add a unit" in response.content.decode() or "Not an amount" in response.content.decode()
    assert not recipe.versions.filter(household=me).exists()


def test_editing_my_own_copy_again_adds_another_version(me, soba):
    recipe, seed = soba
    first = service.create_private_version(
        me, seed, service.RecipeChanges(title="One", ingredients=[], steps=[])
    )
    second = service.create_private_version(
        me, first, service.RecipeChanges(title="Two", ingredients=[], steps=[])
    )
    assert (first.number, second.number) == (2, 3)
    first.refresh_from_db()
    assert first.title == "One"


def test_cannot_edit_with_another_households_ingredient(me, them, soba):
    _, seed = soba
    theirs = ingredient("their-spice", owner=them)
    changes = service.RecipeChanges(
        title="X", ingredients=[service.IngredientLine(theirs, Decimal(1))], steps=[]
    )
    with pytest.raises(Http404):
        service.create_private_version(me, seed, changes)
    with pytest.raises(Http404):
        service.create_private_version(
            them,
            service.create_private_version(me, seed, service.RecipeChanges("Mine", [], [])),
            service.RecipeChanges("Theirs", [], []),
        )


def test_step_order_rules_survive_an_edit(me, rule):
    _, version = make_recipe("two-steps", rule, steps=[("First.", 1, 0), ("Second.", 1, 0)])
    second = version.steps.get(key="s1")
    PrepStep.after.through.objects.create(
        from_prepstep=second, to_prepstep=version.steps.get(key="s0")
    )
    new = service.create_private_version(
        me,
        version,
        service.RecipeChanges(
            "Two steps",
            [],
            [service.StepLine("First.", 1, 0, "s0"), service.StepLine("Second!", 2, 0, "s1")],
        ),
    )
    assert [step.key for step in new.steps.get(key="s1").after.all()] == ["s0"]


def test_new_recipe_is_private(client, me, them, rule):
    rice = ingredient("rice")
    data = edit_data(
        [{"ingredient": rice.pk, "amount": "100 g"}],
        [{"text": "Cook it.", "active_minutes": 5, "hands_off_minutes": 15}],
        title="Plain rice",
        servings=2,
    )
    data["storage_rule"] = rule.pk
    data["ing-INITIAL_FORMS"] = data["step-INITIAL_FORMS"] = 0
    response = client.post(reverse("catalog:recipe_new"), data)
    assert response.status_code == 302
    recipe = Recipe.objects.get(owner=me)
    assert recipe.current_version_for(me).ingredients.get().amount == Decimal("200")
    assert service.recipe_list(them) == []


# Household ingredients


def test_household_ingredient_rename_and_retag(client, me, rule):
    yuzu = ingredient("yuzu-kosho", owner=me, name="Yuzu kosho")
    recipe, _ = make_recipe("yuzu-chicken", rule, owner=me, lines=[(yuzu, "10")])
    page = client.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    assert f'id="ingredient-{yuzu.pk}"' in page

    response = client.post(
        reverse("catalog:ingredient_edit", args=[yuzu.pk]),
        {
            f"ing{yuzu.pk}-name": "Yuzu pepper paste",
            f"ing{yuzu.pk}-category": "condiments-sauces",
            f"ing{yuzu.pk}-exclusion_tags": ["soy", "wheat"],
            "next": reverse("catalog:recipe", args=[recipe.pk]),
        },
    )
    assert response.status_code == 302
    yuzu.refresh_from_db()
    assert yuzu.name == "Yuzu pepper paste"
    assert yuzu.exclusion_tags == ["soy", "wheat"]
    assert yuzu.category == "condiments-sauces"


def test_shared_and_other_households_ingredients_cant_be_edited(client, me, them):
    shared = ingredient("rice")
    theirs = ingredient("their-spice", owner=them)
    for item in (shared, theirs):
        url = reverse("catalog:ingredient_edit", args=[item.pk])
        assert client.get(url).status_code == 404
        assert client.post(url, {f"ing{item.pk}-name": "Hacked"}).status_code == 404
        with pytest.raises(Http404):
            service.rename_household_ingredient(me, item, "Hacked")
    theirs.refresh_from_db()
    assert theirs.name != "Hacked"


def test_retag_rejects_unknown_tags(me):
    mine = ingredient("mystery", owner=me)
    with pytest.raises(service.RecipeEditError):
        service.retag_household_ingredient(me, mine, ["glitter"])


def test_user_text_is_escaped_everywhere(client, me, rule):
    sneaky = ingredient("sneaky", owner=me, name='<img src=x onerror="alert(1)">')
    recipe, _ = make_recipe(
        "x",
        rule,
        owner=me,
        title='<script>alert("t")</script> & co',
        lines=[(sneaky, "5")],
        steps=[("<b>step</b>", 1, 0)],
    )
    pages = [
        client.get(reverse("catalog:recipes")),
        client.get(reverse("catalog:recipes"), {"q": "<script>"}),
        client.get(reverse("catalog:recipe", args=[recipe.pk])),
        client.get(reverse("catalog:recipe_edit", args=[recipe.pk])),
        client.get(reverse("catalog:ingredient_edit", args=[sneaky.pk])),
    ]
    for response in pages:
        body = response.content.decode()
        assert response.status_code == 200
        assert "<script>alert" not in body
        assert "<img src=x" not in body
        assert "<b>step</b>" not in body
        assert "&amp;amp;" not in body


def test_detail_shows_rotation_weeks(client, me, soba):
    from planning.models import PlanTemplate, TemplateMeal
    from rotation.models import Rotation, RotationEntry
    from rotation.services.weeks import household_today, week_start

    recipe, version = soba
    template = PlanTemplate.objects.create(household=me, name="Noodle week", days=3)
    TemplateMeal.objects.create(template=template, recipe_version=version, day=0, slot="dinner")
    monday = week_start(household_today(me))
    rotation = Rotation.objects.create(household=me, is_on=True, started_on=monday)
    RotationEntry.objects.create(rotation=rotation, position=0, template=template)

    body = client.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    assert "In Noodle week" in body
    assert f"Next: {monday:%b} {monday.day}" in body


# Follow-ups from the #117 review (#122)


def test_huge_amount_and_overlong_step_key_are_form_errors(client, me, soba):
    recipe, _ = soba
    url = reverse("catalog:recipe_edit", args=[recipe.pk])
    rows, steps = initial_post(client.get(url))
    rows[0].update(amount="999999999 lb")
    response = client.post(url, edit_data(rows, steps))
    assert response.status_code == 200
    assert "That amount is too big." in response.content.decode()

    rows, steps = initial_post(client.get(url))
    steps[0]["key"] = "k" * 61
    response = client.post(url, edit_data(rows, steps))
    assert response.status_code == 200
    assert not recipe.versions.filter(household=me).exists()


def test_service_turns_model_validation_into_an_edit_error(me, soba):
    _, seed = soba
    noodles = seed.ingredients.first().ingredient
    huge = service.RecipeChanges("Huge", [service.IngredientLine(noodles, Decimal(10) ** 9)], [])
    with pytest.raises(service.RecipeEditError):
        service.create_private_version(me, seed, huge)
    too_many = service.RecipeChanges("X" * 200, [], [])
    with pytest.raises(service.RecipeEditError):
        service.create_private_version(me, seed, too_many)
    assert not seed.recipe.versions.filter(household=me).exists()


def test_swapping_a_rows_ingredient_rereads_the_amount(client, me, soba):
    recipe, _ = soba
    tofu = ingredient("tofu")
    url = reverse("catalog:recipe_edit", args=[recipe.pk])

    # 1 green onion (count) swapped to tofu (mass) with the text left as "1": needs a unit.
    rows, steps = initial_post(client.get(url))
    assert rows[1]["amount"] == "1"
    rows[1]["ingredient"] = tofu.pk
    response = client.post(url, edit_data(rows, steps))
    assert response.status_code == 200
    assert "Add a unit" in response.content.decode()

    # Soba "57 g" swapped to tofu: tofu gets 57 g a serving, not soba's exact 56.699 g.
    rows, steps = initial_post(client.get(url))
    rows[0]["ingredient"] = tofu.pk
    assert client.post(url, edit_data(rows, steps)).status_code == 302
    new = recipe.versions.get(household=me)
    assert new.ingredients.get(ingredient=tofu).amount == Decimal("228")


def test_search_announces_the_count_to_screen_readers(client, me, soba):
    page = client.get(reverse("catalog:recipes")).content.decode()
    assert 'id="recipe-count"' in page and 'role="status"' in page
    assert re.search(r">1 recipe\s*</p>", page)
    assert 'id="recipe-results" class="recipe-results" aria-label="Recipes">' in page

    fragment = client.get(
        reverse("catalog:recipes"),
        {"q": "zzz"},
        headers={"HX-Request": "true", "HX-Target": "recipe-results"},
    ).content.decode()
    assert re.search(
        r'<p id="recipe-count" hx-swap-oob="innerHTML">No recipes match “zzz”\s*</p>', fragment
    )


def test_recipe_list_varies_on_htmx_headers(client, me, soba):
    vary = client.get(reverse("catalog:recipes"))["Vary"]
    assert "HX-Request" in vary and "HX-Target" in vary


def test_ingredient_rename_and_retag_save_together(client, me, monkeypatch):
    mine = ingredient("mystery", owner=me, name="Mystery")

    def fail(*args, **kwargs):
        raise service.RecipeEditError("nope")

    monkeypatch.setattr(service, "retag_household_ingredient", fail)
    response = client.post(
        reverse("catalog:ingredient_edit", args=[mine.pk]),
        {f"ing{mine.pk}-name": "Renamed", f"ing{mine.pk}-category": "other"},
    )
    assert response.status_code == 200
    mine.refresh_from_db()
    assert mine.name == "Mystery"


def test_fractional_servings_survive_an_unchanged_save(client, me, rule):
    rice = ingredient("rice")
    recipe, version = make_recipe(
        "half-batch", rule, yield_amount="2.5", lines=[(rice, "100")], steps=[("Cook.", 5, 0)]
    )
    url = reverse("catalog:recipe_edit", args=[recipe.pk])
    rows, steps = initial_post(client.get(url))
    assert client.get(url).context["recipe_form"].initial["servings"] == "2.5"
    assert (
        client.post(url, edit_data(rows, steps, title="Half batch", servings="2.5")).status_code
        == 302
    )
    new = recipe.versions.get(household=me)
    assert new.yield_amount == Decimal("2.5")
    assert new.ingredients.get().amount == Decimal("100")


def test_household_edit_stays_current_after_a_seed_update(client, me, soba):
    recipe, seed = soba
    mine = service.create_private_version(me, seed, service.RecipeChanges("My soba", [], []))
    newer_seed = RecipeVersion.objects.create(
        recipe=recipe,
        number=mine.number + 1,
        title="Sesame soba noodles v2",
        yield_amount=Decimal(4),
        yield_unit="count",
        storage_rule=seed.storage_rule,
        content_hash="v2",
    )
    newer_seed.seal()
    assert client.get(reverse("catalog:recipe", args=[recipe.pk])).context["version"] == mine
    assert titles(client.get(reverse("catalog:recipes"))) == ["My soba"]
    edit = client.get(reverse("catalog:recipe_edit", args=[recipe.pk]))
    assert edit.context["version"] == mine


# Query counts stay flat as pages grow


def queries(client, url):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as captured:
        assert client.get(url).status_code == 200
    return len(captured)


def test_list_queries_do_not_grow(client, me, rule, django_assert_num_queries):
    for n in range(3):
        make_recipe(f"r{n}", rule, steps=[("Go.", 1, 1)])
    url = reverse("catalog:recipes")
    few = queries(client, url)
    for n in range(3, 15):
        make_recipe(f"r{n}", rule, steps=[("Go.", 1, 1)])
    with django_assert_num_queries(few):
        client.get(url)


def test_detail_queries_do_not_grow(client, me, rule, django_assert_num_queries):
    from planning.models import PlanTemplate, TemplateMeal
    from rotation.models import Rotation, RotationEntry
    from rotation.services.weeks import household_today, week_start

    lines = [(ingredient(f"i{n}"), "10") for n in range(12)]
    small, small_version = make_recipe("small", rule, lines=lines[:2])
    big, big_version = make_recipe("big", rule, lines=lines)
    rotation = Rotation.objects.create(
        household=me, is_on=True, started_on=week_start(household_today(me))
    )
    for position in range(6):
        template = PlanTemplate.objects.create(household=me, name=f"Plan {position}", days=1)
        version = small_version if position == 0 else big_version
        TemplateMeal.objects.create(template=template, recipe_version=version, day=0, slot="lunch")
        RotationEntry.objects.create(rotation=rotation, position=position, template=template)

    few = queries(client, reverse("catalog:recipe", args=[small.pk]))
    with django_assert_num_queries(few):
        body = client.get(reverse("catalog:recipe", args=[big.pk])).content.decode()
    assert body.count('use-row__title">Rotation</span>') == 5


def test_edit_queries_do_not_grow(client, me, rule, django_assert_num_queries):
    lines = [(ingredient(f"i{n}"), "10") for n in range(12)]
    small, _ = make_recipe("small", rule, lines=lines[:2])
    big, _ = make_recipe("big", rule, lines=lines)
    few = queries(client, reverse("catalog:recipe_edit", args=[small.pk]))
    with django_assert_num_queries(few):
        client.get(reverse("catalog:recipe_edit", args=[big.pk]))


def test_edit_page_uses_the_shared_number_stepper(client, me, soba):
    recipe, _ = soba
    html = client.get(reverse("catalog:recipe_edit", args=[recipe.pk])).content.decode()
    assert 'class="stepper" data-stepper data-min="1" data-max="50"' in html
    assert 'name="servings" value="4"' in html and "data-stepper-up" in html


def test_recipe_page_puts_title_serves_and_actions_in_the_phone_top_bar(client, me, soba):
    recipe, _ = soba
    html = client.get(reverse("catalog:recipe", args=[recipe.pk])).content.decode()
    bar = html.split('<header class="top-bar">')[1].split("</header>")[0]
    assert "Sesame soba noodles" in bar and "Serves 4" in bar
    assert 'aria-label="Edit recipe"' in bar and "favorite-toggle--bar" in bar
    assert "Ask Callie about this dish..." in html
