from .onboarding import Theme, Units
from .profiles import profile_id
from .scoping import current_household, current_role


def household_display(request):
    """`theme`, `display_units`, `household_name`, `household_role`, and `you_profile_id` (the
    signed-in login's own eater profile, for "You" labels) for every template. Visitors get the
    defaults."""
    household = current_household(request)
    if household is None:
        return {"theme": Theme.LIGHT.value, "display_units": Units.METRIC.value}
    return {
        "theme": household.theme,
        "display_units": household.units,
        "household_name": household.name,
        "household_role": current_role(request),
        # A callable, so pages without eater labels skip the query.
        "you_profile_id": lambda: profile_id(request.user),
    }
