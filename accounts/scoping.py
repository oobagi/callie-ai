"""Household scoping rules every service follows.

The household always comes from the signed-in login, never from a submitted ID: the household
it owns, or the one it joined as an Adult or a Child (docs/accounts.md#roles). Any nested ID is
looked up inside that household, so another household's ID is a 404.

What a login may do there depends on its role. `get_household` checks it on every request:
reads need any role; writes need Adult or Owner unless the view asks for less (a Child may tick
shopping items and prep steps) or more (owner-only actions).
"""

from enum import StrEnum

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, Q, QuerySet
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Household, Membership, Role


class Action(StrEnum):
    VIEW = "view"  # see the plan, recipes, shopping list, and prep
    CHECK = "check"  # tick shopping items and prep steps
    EDIT = "edit"  # change plans, recipes, rotation, household settings; Callie and AI plans
    MANAGE = "manage"  # invites, roles, members, connected agents, deleting the household


ALLOWED = {
    Role.OWNER: frozenset(Action),
    Role.ADULT: frozenset({Action.VIEW, Action.CHECK, Action.EDIT}),
    Role.CHILD: frozenset({Action.VIEW, Action.CHECK}),
}
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def can(role, action: Action) -> bool:
    """Whether `role` may do `action`. No role may do nothing."""
    return role is not None and action in ALLOWED[Role(role)]


def household_and_role(user) -> tuple[Household | None, Role | None]:
    """The login's household and its role there, or (None, None).

    A membership wins over an owned household: while a login is a member elsewhere, its own
    household stays saved and untouched.
    """
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return None, None
    membership = Membership.objects.select_related("household").filter(user=user).first()
    if membership is not None:
        return membership.household, Role(membership.role)
    household = Household.objects.filter(owner=user).first()
    return (household, Role.OWNER) if household is not None else (None, None)


def role_in(user, household) -> Role | None:
    """The login's role in `household`, or None when that isn't its current household."""
    current, role = household_and_role(user)
    if current is None or household is None or current.pk != getattr(household, "pk", household):
        return None
    return role


def acting_households(user, action: Action = Action.EDIT) -> QuerySet:
    """The household ids `user` may do `action` in (none, or their current one), as a subquery.

    Services that recheck the actor inside a transaction filter on it, so a removed member or a
    Child finds nothing, without an extra query:
    `filter(pk=..., household__in=acting_households(user))`.
    """
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return Household.objects.none().values("pk")
    roles = [role for role in Role if can(role, action)]
    joined = Q(logins__user=user, logins__role__in=[r for r in roles if r != Role.OWNER])
    if Role.OWNER in roles:
        # Their own household counts only while they aren't a member elsewhere.
        joined |= Q(owner=user) & ~Exists(Membership.objects.filter(user=user))
    return Household.objects.filter(joined).values("pk")


def _resolve(request) -> None:
    if not hasattr(request, "_household"):
        request._household, request._household_role = household_and_role(
            getattr(request, "user", None)
        )


def current_household(request) -> Household | None:
    """The signed-in login's household, or None for visitors. Cached on the request."""
    _resolve(request)
    return request._household


def current_role(request) -> Role | None:
    """The signed-in login's role in `current_household`, or None. Cached on the request."""
    _resolve(request)
    return request._household_role


def get_household(request, action: Action | None = None) -> Household:
    """The household for this request, once the login's role allows `action`.

    403 for visitors and for a role that may not; 404 if the login has no household. Without an
    `action`, reads need VIEW and writes need EDIT.
    """
    if not request.user.is_authenticated:
        raise PermissionDenied
    household = current_household(request)
    if household is None:
        raise Http404
    if action is None:
        action = Action.VIEW if request.method in SAFE_METHODS else Action.EDIT
    if not can(current_role(request), action):
        raise PermissionDenied
    return household


def get_for_household_or_404(model_or_queryset, household, *, via="household", **lookup):
    """Fetch one object that belongs to `household`, or raise Http404.

    `via` is the lookup path from the object to its household, for example
    `"plan__household"` for a meal.
    """
    # A missing or unsaved owner could match shared rows through an empty path.
    if household is None or getattr(household, "pk", None) is None:
        raise Http404
    try:
        return get_object_or_404(model_or_queryset, **{via: household}, **lookup)
    except ValueError, ValidationError:
        raise Http404 from None


class StaleRevision(Exception):
    """The object changed since the client read it. The UI shows "Plan changed, reload."."""


def check_revision(obj, revision) -> None:
    """Lock `obj`'s row and raise `StaleRevision` unless its saved revision is `revision`.

    Call inside `transaction.atomic()` and bump the revision in the same transaction, so two
    writes based on the same revision can never both land.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("check_revision must run inside transaction.atomic().")
    try:
        expected = int(revision)
    except (TypeError, ValueError) as error:
        raise StaleRevision from error
    current = (
        type(obj)
        ._base_manager.select_for_update()
        .filter(pk=obj.pk)
        .values_list("revision", flat=True)
        .first()
    )
    if current is None or current != expected:
        raise StaleRevision
