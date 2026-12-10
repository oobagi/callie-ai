"""Recipe edit and household ingredient forms. Amounts are typed in display units."""

from decimal import Decimal, InvalidOperation

from django import forms
from django.forms import formset_factory

from catalog.models import Category, ExclusionTag, StorageRule
from catalog.services import recipes as recipe_service
from planning.services.quantities import QuantityError, format_quantity, parse_quantity

# Per serving x up to 50 servings stays under the stored 10**9 limit for a batch line.
MAX_ROW_AMOUNT = Decimal(10) ** 7


class RecipeForm(forms.Form):
    title = forms.CharField(label="Name", max_length=160)
    # Decimal, so a fractional yield (AI recipes can have one) survives an unchanged save.
    servings = forms.DecimalField(
        label="Servings per batch",
        min_value=Decimal("0.001"),
        max_value=50,
        max_digits=6,
        decimal_places=3,
        widget=forms.NumberInput(attrs={"step": "any"}),
    )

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


class IngredientChoices:
    """The household's ingredients, read once and shared by every row of the edit form."""

    def __init__(self, household):
        ingredients = list(recipe_service.usable_ingredients(household))
        self.by_pk = {ingredient.pk: ingredient for ingredient in ingredients}
        self.choices = [("", "Choose an ingredient")] + [(i.pk, i.name) for i in ingredients]


class IngredientLineForm(forms.Form):
    """One ingredient row. `amount` is per serving for dishes, per batch for components.

    `exact`, `shown`, and `original` carry the stored amount, the text first shown for it, and
    the row's ingredient, so saving an untouched row keeps the exact amount instead of the
    rounded display. A row whose ingredient changed always re-reads its amount.
    """

    ingredient = forms.TypedChoiceField(label="Ingredient", coerce=int)
    amount = forms.CharField(label="Amount", max_length=40)
    exact = forms.CharField(required=False, max_length=40, widget=forms.HiddenInput)
    shown = forms.CharField(required=False, max_length=40, widget=forms.HiddenInput)
    original = forms.IntegerField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, ingredients: IngredientChoices, **kwargs):
        super().__init__(*args, **kwargs)
        self.ingredients = ingredients
        field = self.fields["ingredient"]
        field.choices = ingredients.choices
        field.widget.attrs.update({"class": "form-select line__ingredient"})
        self.fields["amount"].widget.attrs.update(
            {"class": "form-control line__amount", "placeholder": "2 oz", "autocomplete": "off"}
        )

    def clean_ingredient(self):
        return self.ingredients.by_pk[self.cleaned_data["ingredient"]]

    def _exact(self, data, ingredient, text):
        """The carried exact amount, only for an untouched row."""
        if data.get("original") != ingredient.pk or not data.get("exact"):
            return None
        if text.strip() != (data.get("shown") or "").strip():
            return None
        try:
            amount = Decimal(data["exact"])
        except InvalidOperation:
            return None
        return amount if amount.is_finite() and amount > 0 else None

    def clean(self):
        data = super().clean()
        ingredient, text = data.get("ingredient"), data.get("amount")
        if ingredient is None or not text:
            return data
        quantity = self._exact(data, ingredient, text)
        if quantity is None:
            try:
                quantity = parse_quantity(text, ingredient.unit_dimension).amount
            except QuantityError as error:
                self.add_error("amount", str(error))
                return data
        if quantity >= MAX_ROW_AMOUNT:
            self.add_error("amount", "That amount is too big.")
            return data
        data["quantity"] = quantity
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
    key = forms.SlugField(required=False, max_length=60, widget=forms.HiddenInput)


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
            {
                "ingredient": line.ingredient.pk,
                "amount": shown,
                "exact": str(exact),
                "shown": shown,
                "original": line.ingredient.pk,
            }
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
    multiplier = Decimal(1) if is_component or not servings else servings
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
        yield_amount=servings if servings and not is_component else None,
        storage_rule=recipe_form.cleaned_data.get("storage_rule"),
    )
