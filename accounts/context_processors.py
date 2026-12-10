from .onboarding import Theme, Units
from .scoping import current_household


def household_display(request):
    """`theme` and `display_units` for every template. Visitors get the defaults."""
    household = current_household(request)
    if household is None:
        return {"theme": Theme.LIGHT.value, "display_units": Units.METRIC.value}
    return {"theme": household.theme, "display_units": household.units}
