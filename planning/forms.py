"""Forms for the planning pages."""

from decimal import Decimal

from django import forms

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
