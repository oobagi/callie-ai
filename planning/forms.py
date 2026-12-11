"""Forms for the planning pages: Shopping (#38), and the plan page's manual edits (#37,
docs/library.md#editing).

An edit form carries the plan revision the page showed, so a stale form is caught by the edit
service. Choices come from the view: the plan's own days and the household's own people and
recipes, so a posted value from elsewhere is a form error, never an edit.
"""

from decimal import Decimal

from django import forms

from accounts.forms import parse_amount
from planning.models import ShoppingItem
from planning.services.quantities import display_units


class AmountForm(forms.Form):
    """Edit amount: a number in one of the household's display units."""

    amount = forms.DecimalField(
        label="Amount",
        min_value=Decimal("0.001"),
        max_digits=12,
        decimal_places=3,
        error_messages={
            "required": "Enter an amount.",
            "invalid": "Enter a number, like 2 or 1.5.",
            "min_value": "Enter an amount greater than zero.",
            "max_digits": "That amount is too large.",
            "max_whole_digits": "That amount is too large.",
            "max_decimal_places": "Use at most 3 decimal places.",
        },
        widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
    )
    unit = forms.ChoiceField(label="Unit", required=False)

    def __init__(self, *args, dimension: str, units: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.factors = dict(display_units(dimension, units))
        if self.factors:
            self.fields["unit"].choices = [(symbol, symbol) for symbol in self.factors]
            self.fields["unit"].required = True
        else:
            del self.fields["unit"]

    def stored_amount(self) -> Decimal:
        """The entered amount in stored units (g, mL, or a count)."""
        amount = self.cleaned_data["amount"]
        unit = self.cleaned_data.get("unit")
        return amount * self.factors[unit] if unit else amount


class AddItemForm(forms.Form):
    """Add an item of the household's own, like paper towels."""

    name = forms.CharField(
        label="Add an item",
        max_length=ShoppingItem._meta.get_field("name").max_length,
        error_messages={"required": "Enter an item name."},
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": "Add an item"}),
    )


# ---------- Plan edits (#37) ----------

KEEP_BOTH = "keep"
REPLACE = "replace"


class EditForm(forms.Form):
    revision = forms.CharField(widget=forms.HiddenInput)


class RecipeForm(EditForm):
    recipe = forms.ModelChoiceField(
        queryset=None,
        error_messages={"required": "Pick a recipe.", "invalid_choice": "Pick a recipe."},
    )

    def __init__(self, *args, versions, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["recipe"].queryset = versions


class ServingsForm(EditForm):
    servings = forms.CharField(required=False)

    def clean_servings(self):
        text = self.cleaned_data["servings"].strip()
        if not text:
            return None
        amount = parse_amount(text)
        if amount is None:
            raise forms.ValidationError("Enter servings as a number, like 2 or 1½.")
        return amount


class EatersForm(EditForm):
    eaters = forms.ModelMultipleChoiceField(
        queryset=None, required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args, members, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["eaters"].queryset = members

    def clean_eaters(self):
        eaters = self.cleaned_data["eaters"]
        if not eaters:
            raise forms.ValidationError("Pick at least one person.")
        return eaters


class MoveForm(EditForm):
    """`cell` is "<day>|<slot>". `on_clash` says what to do with meals already in that slot."""

    cell = forms.ChoiceField(error_messages={"required": "Tap a slot."})
    on_clash = forms.ChoiceField(
        choices=[(KEEP_BOTH, "Keep both"), (REPLACE, "Replace")], required=False
    )

    def __init__(self, *args, cells, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cell"].choices = [(value, value) for value in cells]
        self.fields["cell"].error_messages["invalid_choice"] = "Tap a slot inside the plan."

    def clean_on_clash(self):
        return self.cleaned_data["on_clash"] or KEEP_BOTH


class CookDayForm(EditForm):
    day = forms.ChoiceField(error_messages={"required": "Pick a day."})

    def __init__(self, *args, days, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["day"].choices = [(value, value) for value in days]
        self.fields["day"].error_messages["invalid_choice"] = "Pick a day that isn't a cook day."
