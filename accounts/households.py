"""Household logins: invites, members, and roles (docs/accounts.md#roles).

The Owner is `Household.owner`. Other logins join by emailed invite as an Adult or a Child
(`Membership`). A login is in one household at a time; one that owns a household keeps it,
untouched, while it is a member elsewhere, and goes back to it on leaving or removal.

Nothing here copies or grants AI allowance: limits are counted per household (docs/ai.md#limits),
so a new member shares the household's.
"""

import datetime
import hashlib
import secrets
from dataclasses import dataclass

from allauth.account.models import EmailAddress
from allauth.utils import generate_unique_username
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Household, Invite, Membership, Role
from .scoping import get_for_household_or_404
from .services import EMAIL_TAKEN

INVITE_DAYS = 7
MAX_PENDING_INVITES = 20
# Each send makes an Invite row (a re-invite too), so rows count the emails sent.
MAX_SENDS_PER_DAY = 10
RESEND_AFTER = datetime.timedelta(hours=1)
MAX_SENDS_PER_ADDRESS = 3  # invite emails one address gets an hour, from all households
TOO_MANY_SENDS = "You've sent 10 invites today. Try again tomorrow."
RESEND_WAIT = "An invite went to that address in the last hour. Wait before sending another."
OWNER_WITH_MEMBERS = (
    "Your own household has other members. Remove them in Settings first, so it isn't left "
    "without an Owner, then open this invite again."
)
ELSEWHERE = "You're in another household. Leave it first."
CONFIRM_FIRST = "Confirm your email before you send invites."
OWNER_AWAY = "Whoever sent this invite has joined another household. Ask them for a new one."
MEMBER_ROLES = (Role.ADULT, Role.CHILD)


class InviteError(Exception):
    """An invite can't be sent or accepted. The message is shown as is."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _role(value) -> Role:
    try:
        role = Role(value)
    except ValueError:
        raise InviteError("Pick Adult or Child.") from None
    if role not in MEMBER_ROLES:
        raise InviteError("Pick Adult or Child.")
    return role


# --- Who is in the household -------------------------------------------------------------------


@dataclass(frozen=True)
class Login:
    """One login in the household, for the Members list."""

    user: object
    role: Role
    membership_id: int | None  # None for the Owner

    @property
    def name(self) -> str:
        return self.user.get_full_name() or self.user.email


def household_logins(household: Household) -> list[Login]:
    """The Owner first, then members in the order they joined."""
    logins = [Login(household.owner, Role.OWNER, None)]
    for membership in household.logins.select_related("user"):
        logins.append(Login(membership.user, Role(membership.role), membership.pk))
    return logins


def pending_invites(household: Household, now=None) -> list[Invite]:
    """Invites not yet used, revoked, or expired, newest first."""
    now = now or timezone.now()
    return list(
        household.invites.filter(accepted_at=None, revoked_at=None, expires_at__gt=now).order_by(
            "-created_at", "-id"
        )
    )


def _in_household(household: Household, email: str) -> bool:
    users = get_user_model().objects.filter(email__iexact=email)
    return (
        users.filter(pk=household.owner_id).exists()
        or household.logins.filter(user__in=users).exists()
    )


# --- Invites -----------------------------------------------------------------------------------


@transaction.atomic
def create_invite(household: Household, invited_by, email: str, role) -> tuple[Invite, str]:
    """Make an invite and return it with its raw token, which goes only into the email.

    Inviting the same address again replaces its pending invite. Raises `InviteError` for a bad
    address, a bad role, someone already in the household, too many pending invites, or a send
    limit: 10 emails per household a day, one per address an hour, and 3 an hour to one address
    from all households. The sender's own email must be verified.
    """
    email = (email or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        raise InviteError("Enter an email address.") from None
    role = _role(role)
    if invited_by is not None and not email_verified(invited_by, invited_by.email):
        raise InviteError(CONFIRM_FIRST)
    Household.objects.select_for_update().filter(pk=household.pk).first()
    if _in_household(household, email):
        raise InviteError("That person is already in your household.")
    now = timezone.now()
    sent = household.invites.filter(created_at__gt=now - datetime.timedelta(days=1))
    if sent.count() >= MAX_SENDS_PER_DAY:
        raise InviteError(TOO_MANY_SENDS)
    if sent.filter(email=email, created_at__gt=now - RESEND_AFTER).exists():
        raise InviteError(RESEND_WAIT)
    to_address = Invite.objects.filter(email=email, created_at__gt=now - RESEND_AFTER)
    if to_address.count() >= MAX_SENDS_PER_ADDRESS:
        raise InviteError(RESEND_WAIT)  # same words, so it doesn't say other households invited
    household.invites.filter(email=email, accepted_at=None, revoked_at=None).update(revoked_at=now)
    if len(pending_invites(household, now)) >= MAX_PENDING_INVITES:
        raise InviteError("Too many pending invites. Revoke some first.")
    token = secrets.token_urlsafe(32)
    invite = Invite.objects.create(
        household=household,
        email=email,
        role=role,
        token_hash=_hash(token),
        invited_by=invited_by,
        expires_at=now + datetime.timedelta(days=INVITE_DAYS),
    )
    return invite, token


def find_invite(token: str) -> Invite | None:
    """The invite a link's token is for, used or not, or None."""
    if not token or len(token) > 100:
        return None
    return (
        Invite.objects.select_related("household", "invited_by")
        .filter(token_hash=_hash(token))
        .first()
    )


def invite_problem(invite: Invite | None, now=None) -> str:
    """Why an invite link no longer works, in words, or "" while it does."""
    now = now or timezone.now()
    if invite is None:
        return "This invite link isn't valid."
    if invite.revoked_at is not None:
        return "This invite was cancelled. Ask for a new one."
    if invite.accepted_at is not None:
        return "This invite was already used."
    if invite.expires_at <= now:
        return "This invite expired. Ask for a new one."
    if Membership.objects.filter(user_id=invite.household.owner_id).exists():
        return OWNER_AWAY
    return ""


def revoke_invite(household: Household, invite_id) -> Invite:
    """Cancel a pending invite. Another household's invite is a 404. Safe to repeat."""
    with transaction.atomic():
        invite = get_for_household_or_404(
            Invite.objects.select_for_update(), household, pk=invite_id
        )
        if invite.revoked_at is None and invite.accepted_at is None:
            invite.revoked_at = timezone.now()
            invite.save(update_fields=["revoked_at"])
    return invite


def email_verified(user, email: str) -> bool:
    return EmailAddress.objects.filter(user=user, email__iexact=email, verified=True).exists()


def accept_invite(user, token: str) -> Membership:
    """Join the invite's household as its role. Single use.

    The login's verified email must be the invited one. A login in another household as a
    member must leave it first. A login that owns a household keeps it saved; joining doesn't
    change it, but its other members must be removed first so it is never left without its
    Owner, and its pending invites are cancelled. An invite from an Owner who is now a member
    elsewhere is refused. Raises `InviteError` with the reason.
    """
    token_hash = _hash(token or "")
    with transaction.atomic():
        # Households first, in pk order, then the invite row: the order create_invite and an
        # Owner joining elsewhere use too, so two accepts can't deadlock.
        target = Invite.objects.filter(token_hash=token_hash).values("household_id")
        owned = Household.objects.filter(owner=user).values("pk")
        locked = {
            h.pk: h
            for h in Household.objects.select_for_update()
            .filter(Q(pk__in=target) | Q(pk__in=owned))
            .order_by("pk")
        }
        invite = Invite.objects.select_for_update().filter(token_hash=token_hash).first()
        if problem := invite_problem(invite):
            raise InviteError(problem)
        if user.email.lower() != invite.email or not email_verified(user, invite.email):
            raise InviteError(f"This invite is for {invite.email}. Log in with that email.")
        household = locked[invite.household_id]
        if household.owner_id == user.pk:
            raise InviteError("You already own this household.")
        current = Membership.objects.select_for_update().filter(user=user).first()
        if current is not None:
            if current.household_id == household.pk:
                raise InviteError("You're already in this household.")
            raise InviteError(ELSEWHERE)
        if Membership.objects.filter(user_id=household.owner_id).exists():
            raise InviteError(OWNER_AWAY)
        own = [h for h in locked.values() if h.owner_id == user.pk]
        if Membership.objects.filter(household__in=own).exists():
            raise InviteError(OWNER_WITH_MEMBERS)
        # Nobody runs the saved household while its Owner is away, so its invites stop working.
        Invite.objects.filter(household__in=own, accepted_at=None, revoked_at=None).update(
            revoked_at=timezone.now()
        )
        try:
            with transaction.atomic():
                membership = Membership.objects.create(
                    user=user, household=household, role=invite.role
                )
        except IntegrityError:  # joined another household at the same moment
            raise InviteError(ELSEWHERE) from None
        invite.accepted_at = timezone.now()
        invite.save(update_fields=["accepted_at"])
    return membership


@transaction.atomic
def create_login_for_invite(invite: Invite, password: str, name: str = ""):
    """A new login for the invited address, with no household of its own yet.

    The address counts as verified: the invite link was sent to it. Raises `ValidationError`
    for a taken email or a weak password.
    """
    User = get_user_model()
    email = invite.email
    user = User(email=email, first_name=(name or "").strip()[:150])
    validate_password(password, user)
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError({"email": EMAIL_TAKEN}, code="email_taken")
    user.username = generate_unique_username([email, "user"])
    user.set_password(password)
    try:
        with transaction.atomic():
            user.save()
    except IntegrityError as error:
        raise ValidationError({"email": EMAIL_TAKEN}, code="email_taken") from error
    EmailAddress.objects.create(user=user, email=email, primary=True, verified=True)
    return user


# --- Members -----------------------------------------------------------------------------------


def change_role(household: Household, membership_id, role) -> Membership:
    """Make a member an Adult or a Child. Another household's member is a 404."""
    role = _role(role)
    membership = get_for_household_or_404(Membership, household, pk=membership_id)
    if membership.role != role:
        membership.role = role
        membership.save(update_fields=["role"])
    return membership


def remove_member(household: Household, membership_id) -> Membership:
    """Take a member out of the household; their next request no longer reaches it. Their own
    login, and any household they own, stay."""
    membership = get_for_household_or_404(
        Membership.objects.select_related("user"), household, pk=membership_id
    )
    membership.delete()
    return membership


def leave_household(user) -> bool:
    """Leave the household `user` joined. False when they weren't a member (an Owner can't
    leave their own household)."""
    deleted, _ = Membership.objects.filter(user=user).delete()
    return bool(deleted)
