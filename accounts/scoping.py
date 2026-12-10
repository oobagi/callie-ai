"""Household scoping rules every service follows.

The household always comes from the signed-in owner, never from a submitted ID. Any nested ID
is looked up inside that household, so another household's ID is a 404.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Household


def current_household(request) -> Household | None:
    """The signed-in owner's household, or None for visitors. Cached on the request."""
    if not hasattr(request, "_household"):
        user = getattr(request, "user", None)
        household = None
        if user is not None and user.is_authenticated:
            household = Household.objects.filter(owner=user).first()
        request._household = household
    return request._household


def get_household(request) -> Household:
    """The household for this request. 403 for visitors, 404 if the owner has none."""
    if not request.user.is_authenticated:
        raise PermissionDenied
    household = current_household(request)
    if household is None:
        raise Http404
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
