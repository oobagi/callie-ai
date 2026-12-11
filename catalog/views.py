"""Recipes pages (#34). Views read and write through catalog/services/recipes.py."""

from dataclasses import dataclass
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers

from accounts.scoping import get_household
from catalog.equipment import EquipmentTile
from catalog.forms import (
    IngredientChoices,
    IngredientEditForm,
    IngredientFormSet,
    RecipeForm,
    StepFormSet,
    build_changes,
    ingredient_initial,
    step_initial,
)
from catalog.models import RecipeKind
from catalog.services import recipes as service
from catalog.templatetags.recipes import DIMENSION_FOR_UNIT
from planning.services.nutrition import recipe_nutrition
from rotation.services.weeks import household_today

FILTERS = [
    (service.Show.ALL, "All", "layout-grid"),
    (service.Show.FAVORITES, "Favorites", "heart"),
    (service.Show.MINE, "My recipes", "chef-hat"),
    (service.Show.QUICK, "Under 30 min", "timer"),
    (service.Show.FREEZES, "Freezes well", "snowflake"),
]


def _library_label(count: int) -> str:
    """The Recipes header line: "24 recipes", "1 recipe", "No recipes yet"."""
    if not count:
        return "No recipes yet"
    return f"{count} recipe{'' if count == 1 else 's'}"


def _page(section_title, **context):
    return {"nav_section": "recipes", "page_title": section_title, **context}


@vary_on_headers("HX-Request", "HX-Target")
@login_required
def recipe_list(request):
    household = get_household(request)
    show = request.GET.get("show", service.Show.ALL)
    if show not in service.Show.CHOICES:
        show = service.Show.ALL
    query = request.GET.get("q", "").strip()[:100]
    cards = service.recipe_list(household, service.RecipeFilters(query=query, show=show))
    context = _page("Recipes", cards=cards, query=query, show=show, filters=FILTERS)
    if request.htmx and request.htmx.target == "recipe-results":
        return render(request, "recipes/_results.html", context)
    # The header line counts the whole library, not the current search.
    everything = cards if show == service.Show.ALL and not query else None
    if everything is None:
        everything = service.recipe_list(household, service.RecipeFilters())
    context["library_label"] = _library_label(len(everything))
    return render(request, "recipes/list.html", context)


@dataclass(frozen=True)
class AmountRow:
    name: str
    dimension: str
    per_serving: Decimal
    batch: Decimal
    ingredient: object = None
    child: object = None


def _serving_factor(version):
    """Batch amount x factor = one serving. A component's serving is its `serving_amount`."""
    if version.recipe.kind == RecipeKind.COMPONENT:
        return version.serving_amount / version.yield_amount
    return 1 / version.yield_amount


def _amount_rows(version, ingredients, components):
    factor = _serving_factor(version)
    rows = [
        AmountRow(
            name=line.ingredient.name,
            dimension=line.ingredient.unit_dimension,
            per_serving=line.amount * factor,
            batch=line.amount,
            ingredient=line.ingredient,
        )
        for line in ingredients
    ]
    components_rows = [
        AmountRow(
            name=part.child.title,
            dimension=DIMENSION_FOR_UNIT[part.unit],
            per_serving=part.amount * factor,
            batch=part.amount,
            child=part.child,
        )
        for part in components
    ]
    return rows, components_rows


def _batch_label(version):
    if version.recipe.kind == RecipeKind.COMPONENT:
        return DIMENSION_FOR_UNIT[version.yield_unit], version.yield_amount
    return "", version.yield_amount


def _ingredient_form(ingredient, data=None):
    return IngredientEditForm(
        data,
        prefix=f"ing{ingredient.pk}",
        initial={
            "name": ingredient.name,
            "category": ingredient.category,
            "exclusion_tags": ingredient.exclusion_tags,
        },
    )


@login_required
def recipe_detail(request, pk):
    household = get_household(request)
    recipe, version = service.get_recipe(household, pk)
    ingredients, components, steps = service.version_lines(version)
    ingredient_rows, component_rows = _amount_rows(version, ingredients, components)
    total = sum(step.active_minutes + step.hands_off_minutes for step in steps)
    hands_off = sum(step.hands_off_minutes for step in steps)
    missing = service.missing_equipment(household, version)
    equipment = [EquipmentTile(item, item.pk not in missing) for item in version.equipment.all()]
    batch_dimension, batch_amount = _batch_label(version)
    today = household_today(household)
    household_ingredients = [row.ingredient for row in ingredient_rows if row.ingredient.owner_id]
    context = _page(
        version.title,
        recipe=recipe,
        version=version,
        is_component=recipe.kind == RecipeKind.COMPONENT,
        ingredient_rows=ingredient_rows,
        component_rows=component_rows,
        steps=steps,
        total_minutes=total,
        hands_off_minutes=hands_off,
        equipment=equipment,
        rule=version.storage_rule,
        sources=list(version.storage_rule.sources.all()),
        batch_dimension=batch_dimension,
        batch_amount=batch_amount,
        nutrition=recipe_nutrition(version),
        is_favorite=service.is_favorite(household, recipe),
        meals=service.upcoming_meals(household, recipe, today),
        rotation=service.rotation_weeks(household, recipe, today),
        rotation_on=getattr(getattr(household, "rotation", None), "is_on", False),
        ingredient_dialogs=[
            (ingredient, _ingredient_form(ingredient))
            for ingredient in dict.fromkeys(household_ingredients)
        ],
        # What a message to Callie from here is about ("make this lighter").
        callie_context={
            "page": "recipe",
            "recipe": recipe.pk,
            "kind": "recipe",
            "label": f"Recipe · {version.title}",
        },
    )
    return render(request, "recipes/detail.html", context)


def _edit_forms(request, household, version, *, new=False):
    is_component = version is not None and version.recipe.kind == RecipeKind.COMPONENT
    units = household.units
    form_kwargs = {"ingredients": IngredientChoices(household)}
    if request.method == "POST":
        recipe_form = RecipeForm(request.POST, show_servings=not is_component, new=new)
        ingredients = IngredientFormSet(request.POST, prefix="ing", form_kwargs=form_kwargs)
        steps = StepFormSet(request.POST, prefix="step")
    elif version is None:
        recipe_form = RecipeForm(initial={"servings": 4}, new=new)
        ingredients = IngredientFormSet(prefix="ing", form_kwargs=form_kwargs)
        steps = StepFormSet(prefix="step")
    else:
        lines, _, step_rows = service.version_lines(version)
        recipe_form = RecipeForm(
            initial={
                "title": version.title,
                "servings": format(version.yield_amount.normalize(), "f"),
            },
            show_servings=not is_component,
        )
        ingredients = IngredientFormSet(
            prefix="ing",
            initial=ingredient_initial(lines, version, units),
            form_kwargs=form_kwargs,
        )
        steps = StepFormSet(prefix="step", initial=step_initial(step_rows))
    return recipe_form, ingredients, steps, is_component


def _render_edit(request, context):
    return render(request, "recipes/edit.html", context)


@login_required
def recipe_edit(request, pk):
    household = get_household(request)
    recipe, version = service.get_recipe(household, pk)
    recipe_form, ingredients, steps, is_component = _edit_forms(request, household, version)
    error = ""
    if request.method == "POST" and all(
        [recipe_form.is_valid(), ingredients.is_valid(), steps.is_valid()]
    ):
        changes = build_changes(recipe_form, ingredients, steps, is_component=is_component)
        try:
            service.create_private_version(household, version, changes)
        except service.RecipeEditError as exc:
            error = str(exc)
        else:
            messages.success(request, "Saved your copy.")
            return redirect("catalog:recipe", pk=recipe.pk)
    context = _page(
        "Edit recipe",
        recipe=recipe,
        version=version,
        recipe_form=recipe_form,
        ingredients=ingredients,
        steps=steps,
        is_component=is_component,
        error=error,
        cancel_url=reverse("catalog:recipe", args=[recipe.pk]),
    )
    return _render_edit(request, context)


@login_required
def recipe_new(request):
    household = get_household(request)
    recipe_form, ingredients, steps, _ = _edit_forms(request, household, None, new=True)
    error = ""
    if request.method == "POST" and all(
        [recipe_form.is_valid(), ingredients.is_valid(), steps.is_valid()]
    ):
        changes = build_changes(recipe_form, ingredients, steps)
        try:
            version = service.create_household_recipe(household, changes)
        except service.RecipeEditError as exc:
            error = str(exc)
        else:
            messages.success(request, "Recipe saved.")
            return redirect("catalog:recipe", pk=version.recipe_id)
    context = _page(
        "New recipe",
        recipe=None,
        version=None,
        recipe_form=recipe_form,
        ingredients=ingredients,
        steps=steps,
        is_component=False,
        error=error,
        cancel_url=reverse("catalog:recipes"),
    )
    return _render_edit(request, context)


@login_required
@require_POST
def recipe_favorite(request, pk):
    household = get_household(request)
    recipe, _ = service.get_recipe(household, pk)
    favorite = service.toggle_favorite(household, recipe)
    if request.htmx:
        return render(
            request,
            "recipes/_favorite.html",
            {
                "recipe": recipe,
                "is_favorite": favorite,
                "size": request.POST.get("size", ""),
                "title": request.POST.get("title", "")[:160],
                "next": request.POST.get("next", ""),
            },
        )
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        target = reverse("catalog:recipe", args=[recipe.pk])
    return redirect(target)


@login_required
def ingredient_edit(request, pk):
    household = get_household(request)
    ingredient = service.get_household_ingredient(household, pk)
    back = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(back, {request.get_host()}, request.is_secure()):
        back = reverse("catalog:recipes")
    if request.method == "GET":
        form = _ingredient_form(ingredient)
    elif request.method == "POST":
        form = _ingredient_form(ingredient, request.POST)
        if form.is_valid():
            try:
                service.update_household_ingredient(
                    household,
                    ingredient,
                    form.cleaned_data["name"],
                    form.cleaned_data["exclusion_tags"],
                    category=form.cleaned_data["category"],
                )
            except service.RecipeEditError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, "Ingredient saved.")
                return redirect(back)
    else:
        return HttpResponseNotAllowed(["GET", "POST"])
    return render(
        request,
        "recipes/ingredient_edit.html",
        _page("Edit ingredient", ingredient=ingredient, form=form, back=back),
    )
