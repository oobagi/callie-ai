from .onboarding import Theme, Units
from .scoping import current_household, current_role


def household_display(request):
    """`theme`, `display_units`, `household_name`, and `household_role` for every template.
    Visitors get the defaults."""
    household = current_household(request)
    if household is None:
        return {"theme": Theme.LIGHT.value, "display_units": Units.METRIC.value}
    return {
        "theme": household.theme,
        "display_units": household.units,
        "household_name": household.name,
        "household_role": current_role(request),
    }
