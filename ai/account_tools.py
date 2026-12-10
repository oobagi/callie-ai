"""Callie's account tools (#71, docs/ai.md#tools, docs/accounts.md#account-deletion).

All three ask first, and each runs the service the Settings pages use:

- `change_login_email` holds the new address as pending (`accounts.services.start_email_change`)
  and emails it the confirm link. The login email changes only when that link is opened.
- `send_password_reset_link` emails allauth's reset link to the login email. A password is never
  typed into the chat or passed through the model.
- `delete_account` deletes the account and its household (`accounts.deletion.delete_account`).

Deleting and changing the email need recent authentication (docs/accounts.md#account-deletion).
In the app the confirm step asks for the password (`ask(..., settings_url=...)`), and the tool
runs only if the run records that check. Over MCP neither tool acts: it returns the Settings
page's link, where the user confirms with their password.

Links point at `SITE_URL`, since a tool has no request. An email-change link shares the Settings
page's resend limit for that address; a reset link can go out once every few minutes per user.
"""

from __future__ import annotations

from allauth.account.adapter import get_adapter
from allauth.account.forms import default_token_generator
from allauth.account.utils import user_pk_to_url_str
from allauth.core import ratelimit
from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpRequest
from django.urls import reverse
from pydantic_ai import RunContext

from accounts.account_views import household_phrase
from accounts.deletion import delete_account as delete_user
from accounts.models import Household
from accounts.scoping import role_in
from accounts.services import email_change_token, start_email_change
from planning.services.edits import EditError

from .tools import CallieDeps, Refusal, Step, ask, asks_first, callie_tools, service

# Seconds before another reset link can go out (allauth's confirm_email cooldown).
RESEND_AFTER = 180
WAIT = "A link went out a few minutes ago. Wait a few minutes before sending another."
NEEDS_PASSWORD = "needs_password"
USE_SETTINGS = "use_settings"


def _owner(ctx: RunContext[CallieDeps]):
    """The signed-in login, fresh from the database, while it is still in this household.
    Account tools change that login only, never another member's."""
    user = get_user_model().objects.filter(pk=getattr(ctx.deps.actor, "pk", None)).first()
    if user is None or role_in(user, ctx.deps.household) is None:
        raise EditError("Only the signed-in account can be changed.")
    return user


def _site(path: str) -> str:
    return f"{settings.SITE_URL}{path}"


def _reset_once(user) -> None:
    """Allow one reset link per user every few minutes."""
    if not cache.add(f"callie-link:reset:{user.pk}", True, timeout=RESEND_AFTER):
        raise EditError(WAIT)


def _email_once(email: str) -> None:
    """The Settings page's resend limit for an email-change link (allauth's `confirm_email`,
    keyed by the address), so the chat and the page share it. The limit is keyed by address
    only, so a bare POST request stands in for the page's."""
    request = HttpRequest()
    request.method = "POST"
    if not ratelimit.consume(request, action="confirm_email", key=email.lower()):
        raise EditError(WAIT)


def _in_settings(ctx: RunContext[CallieDeps], what: str, url_name: str) -> None:
    """Over MCP, account changes that need recent authentication happen in Settings, where the
    user confirms with their password. Refuse with that page's link."""
    if ctx.deps.agent:
        url = _site(reverse(url_name))
        raise Refusal(
            USE_SETTINGS,
            f"To {what}, the user confirms with their password in Callie's Settings: {url}",
            url=url,
        )


def _confirmed_with_password(ctx: RunContext[CallieDeps]) -> None:
    """The user's yes in the app came with a password check, recorded on the run."""
    work = ctx.deps.work
    pending = (work.run.pending_confirmation or {}) if work else {}
    if not (pending.get("approved") and pending.get("reauthenticated")):
        raise Refusal(NEEDS_PASSWORD, "The user has to confirm with their password in the app.")


def _send(template: str, email: str, context: dict) -> None:
    get_adapter().render_mail(template, email, context).send()


@asks_first(callie_tools)
async def change_login_email(ctx: RunContext[CallieDeps], new_email: str) -> Step:
    """Change the login email. Callie sends a link to the new address and the change happens
    when the user opens it. The user confirms first, with their password."""
    _in_settings(ctx, "change the login email", "accounts:settings_email")
    email = new_email.strip().lower()

    def check():
        user = _owner(ctx)
        try:
            validate_email(email)
        except ValidationError:
            raise EditError("That isn't an email address.") from None
        if email == user.email.lower():
            raise EditError("That's already the login email.")
        return user

    await service(check)
    ask(
        ctx,
        f"Change your login email to {email}? Callie sends a link there, and the change happens "
        "when you open it.",
        settings_url=reverse("accounts:settings_email"),
    )
    _confirmed_with_password(ctx)

    def change():
        user = check()
        _email_once(email)
        start_email_change(user, email)
        path = reverse("accounts:settings_email_confirm", args=[email_change_token(user)])
        _send("account/email/email_change", email, {"user": user, "confirm_url": _site(path)})

    await service(change)
    return Step(
        summary=f"Sent a link to {email} to confirm the new login email",
        changed=["account"],
        data={"pending_email": email},
    )


@asks_first(callie_tools)
async def send_password_reset_link(ctx: RunContext[CallieDeps]) -> Step:
    """Email a password reset link to the login email. Never ask for or repeat a password;
    the user sets the new one from the link."""
    user = await service(_owner, ctx)
    ask(ctx, f"Send a password reset link to {user.email}?")

    def send():
        user = _owner(ctx)
        _reset_once(user)
        uid, key = user_pk_to_url_str(user), default_token_generator.make_token(user)
        path = reverse("account_reset_password_from_key", kwargs={"uidb36": uid, "key": key})
        context = {"user": user, "password_reset_url": _site(path), "uid": uid, "key": key}
        _send("account/email/password_reset_key", user.email, context)
        return user.email

    email = await service(send)
    return Step(summary=f"Sent a password reset link to {email}", changed=["account"], data={})


@asks_first(callie_tools)
async def delete_account(ctx: RunContext[CallieDeps]) -> Step:
    """Delete the user's account and their household: saved plans and recipes, the calendar,
    shopping and prep progress, and the rotation. It can't be undone. The user confirms first,
    with their password."""
    _in_settings(ctx, "delete the account", "accounts:settings_delete")

    def check():
        user = _owner(ctx)
        owns = ctx.deps.household.owner_id == user.pk
        saved = not owns and Household.objects.filter(owner=user).exists()
        return user, household_phrase(ctx.deps.household), owns, saved

    user, phrase, owns, saved = await service(check)
    question = (
        f"Delete your account and {phrase}? Saved plans and recipes, the calendar, shopping and "
        "prep progress, and the rotation all go. This can't be undone."
        if owns
        else f"Delete your account? You leave {phrase}; its plans and recipes stay. "
        + ("Your own saved household is deleted too. " if saved else "")
        + "This can't be undone."
    )
    ask(ctx, question, settings_url=reverse("accounts:settings_delete"))
    _confirmed_with_password(ctx)
    await sync_to_async(delete_user)(user)
    return Step(summary="Deleted the account", changed=["account"], data={})
