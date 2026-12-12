"""Which eater profile is the signed-in login, so "You" follows the login and not the Owner.

Eater profiles (`HouseholdMember`) have no login of their own. The Owner's profile is the one
marked `is_owner`. An Adult or Child who joined by invite is matched to the one other profile
with their first name, if there is exactly one (#242). Anyone else has no profile, and every
profile shows by its name.
"""

from .models import HouseholdMember, Role
from .scoping import household_and_role

_CACHE = "_callie_profile_id"


def profile_id(user) -> int | None:
    """The pk of `user`'s own eater profile in their current household, or None.

    Cached on the user object, so one request looks it up once."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if hasattr(user, _CACHE):
        return getattr(user, _CACHE)
    household, role = household_and_role(user)
    found = None
    if household is not None:
        profiles = HouseholdMember.objects.filter(household=household)
        if role == Role.OWNER:
            found = profiles.filter(is_owner=True).values_list("pk", flat=True).first()
        elif name := (user.first_name or "").strip():
            matches = list(
                profiles.filter(is_owner=False, name__iexact=name).values_list("pk", flat=True)[:2]
            )
            found = matches[0] if len(matches) == 1 else None
    setattr(user, _CACHE, found)
    return found


def is_you(member, user) -> bool:
    return member is not None and member.pk == profile_id(user)


def member_label(member, user) -> str:
    """ "You" for the signed-in login's own profile, else the profile's name."""
    return "You" if is_you(member, user) else member.name
