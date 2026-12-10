"""Recipe edit and household ingredient forms. Amounts are typed in display units."""

from decimal import Decimal, InvalidOperation

from django import forms
from django.forms import formset_factory

from catalog.models import Category, ExclusionTag, StorageRule
from catalog.services import recipes as recipe_service
from planning.services.quantities import QuantityError, format_quantity, parse_quantity


class RecipeForm(forms.Form):
    title = forms.CharField(label="Name", max_length=160)
    servings = forms.IntegerField(label="Servings per batch", min_value=1, max_value=50)

    def __init__(self, *args, show_servings=True, new=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["title"].widget.attrs.update(
            {"class": "form-control", "placeholder": "Recipe name", "autocomplete": "off"}
        )
        if "servings" in self.fields:
            self.fields["servings"].widget.attrs.update({"class": "stepper__input"})
        if not show_servings:
            del self.fields["servings"]
        if new:
            self.fields["storage_rule"] = forms.ModelChoiceField(
                label="Keeps like",
                queryset=StorageRule.objects.all(),
                empty_label=None,
                widget=forms.Select(attrs={"class": "form-select"}),
            )


class IngredientLineForm(forms.Form):
    """One ingredient row. `amount` is per serving for dishes, per batch for components.

    `exact` and `shown` carry the stored amount and the text first shown for it, so saving
    without touching a row keeps the exact amount instead of the rounded display.
    """

    ingredient = forms.ModelChoiceField(queryset=None, label="Ingredient")
    amount = forms.CharField(label="Amount", max_length=40)
    exact = forms.CharField(required=False, widget=forms.HiddenInput)
    shown = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, household=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ingredient"].queryset = recipe_service.usable_ingredients(household)
        self.fields["ingredient"].widget.attrs.update({"class": "form-select line__ingredient"})
        self.fields["amount"].widget.attrs.update(
            {"class": "form-control line__amount", "placeholder": "2 oz", "autocomplete": "off"}
        )

    def clean(self):
        data = super().clean()
        ingredient, text = data.get("ingredient"), data.get("amount")
        if ingredient is None or not text:
            return data
        if text.strip() == (data.get("shown") or "").strip() and data.get("exact"):
            try:
                data["quantity"] = Decimal(data["exact"])
                if data["quantity"] > 0:
                    return data
            except InvalidOperation:
                pass
        try:
            data["quantity"] = parse_quantity(text, ingredient.unit_dimension).amount
        except QuantityError as error:
            self.add_error("amount", str(error))
        return data


class StepForm(forms.Form):
    text = forms.CharField(
        label="Step",
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 2, "class": "form-control step-row__text"}),
    )
    active_minutes = forms.IntegerField(
        label="Active min",
        min_value=0,
        max_value=1440,
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control minutes-input"}),
    )
    hands_off_minutes = forms.IntegerField(
        label="Hands-off min",
        min_value=0,
        max_value=1440,
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control minutes-input"}),
    )
    key = forms.CharField(required=False, widget=forms.HiddenInput)


IngredientFormSet = formset_factory(IngredientLineForm, extra=0, can_delete=True)
StepFormSet = formset_factory(StepForm, extra=0, can_delete=True)


class IngredientEditForm(forms.Form):
    name = forms.CharField(
        label="Name", max_length=120, widget=forms.TextInput(attrs={"class": "form-control"})
    )
    category = forms.ChoiceField(
        label="Aisle", choices=Category.choices, widget=forms.Select(attrs={"class": "form-select"})
    )
    exclusion_tags = forms.MultipleChoiceField(
        label="Contains",
        choices=ExclusionTag.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )


# Building the forms from a version, and changes from the forms


def per_serving_factor(version) -> Decimal:
    """Batch amount x factor = the amount the form shows (per serving for dishes)."""
    if version.recipe.kind == "component":
        return Decimal(1)
    return 1 / version.yield_amount


def ingredient_initial(lines, version, units) -> list[dict]:
    factor = per_serving_factor(version)
    rows = []
    for line in lines:
        exact = line.amount * factor
        shown = format_quantity(exact, line.ingredient.unit_dimension, units)
        rows.append(
            {"ingredient": line.ingredient, "amount": shown, "exact": str(exact), "shown": shown}
        )
    return rows


def step_initial(steps) -> list[dict]:
    return [
        {
            "text": step.text,
            "active_minutes": step.active_minutes,
            "hands_off_minutes": step.hands_off_minutes,
            "key": step.key,
        }
        for step in steps
    ]


def build_changes(recipe_form, ingredient_formset, step_formset, *, is_component=False):
    """RecipeChanges from valid forms. Per-serving amounts scale to the batch here."""
    servings = recipe_form.cleaned_data.get("servings")
    multiplier = Decimal(1) if is_component or not servings else Decimal(servings)
    ingredients = [
        recipe_service.IngredientLine(
            ingredient=form.cleaned_data["ingredient"],
            amount=form.cleaned_data["quantity"] * multiplier,
        )
        for form in ingredient_formset.forms
        if form.cleaned_data and not form.cleaned_data.get("DELETE")
    ]
    steps = [
        recipe_service.StepLine(
            text=form.cleaned_data["text"],
            active_minutes=form.cleaned_data.get("active_minutes") or 0,
            hands_off_minutes=form.cleaned_data.get("hands_off_minutes") or 0,
            key=form.cleaned_data.get("key") or "",
        )
        for form in step_formset.forms
        if form.cleaned_data and not form.cleaned_data.get("DELETE")
    ]
    return recipe_service.RecipeChanges(
        title=recipe_form.cleaned_data["title"],
        ingredients=ingredients,
        steps=steps,
        yield_amount=Decimal(servings) if servings and not is_component else None,
        storage_rule=recipe_form.cleaned_data.get("storage_rule"),
    )
