"""Callie's account tools (#71, docs/ai.md#tools, docs/accounts.md#account-deletion).

All three ask first, and each runs the service the Settings pages use:

- `change_login_email` holds the new address as pending (`accounts.services.start_email_change`)
  and emails it the confirm link. The login email changes only when that link is opened.
- `send_password_reset_link` emails allauth's reset link to the login email. A password is never
  typed into the chat or passed through the model.
- `delete_account` deletes the account and its household (`accounts.deletion.delete_account`).
  In the app the confirm step asks for the password (`ask(..., password=True)`); the tool runs
  only if the run records that check. Over MCP the user's own agent confirms, and its call is
  the yes (docs/ai.md#mcp-server).

Links point at `SITE_URL`, since a tool has no request. Each link can go out once every few
minutes per user, like the Settings page's own limit.
"""

from __future__ import annotations

from allauth.account.adapter import get_adapter
from allauth.account.forms import default_token_generator
from allauth.account.utils import user_pk_to_url_str
from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.urls import reverse
from pydantic_ai import RunContext

from accounts.account_views import household_phrase
from accounts.deletion import delete_account as delete_user
from accounts.services import email_change_token, start_email_change
from planning.services.edits import EditError

from .tools import CallieDeps, Refusal, Step, ask, asks_first, callie_tools, service

# Seconds before the same kind of link can go out again (allauth's confirm_email limit).
RESEND_AFTER = 180
WAIT = "A link went out a few minutes ago. Wait a few minutes before sending another."
NEEDS_PASSWORD = "needs_password"


def _owner(ctx: RunContext[CallieDeps]):
    """The signed-in owner, fresh from the database."""
    household = ctx.deps.household
    user = get_user_model().objects.filter(pk=household.owner_id, is_active=True).first()
    if user is None or getattr(ctx.deps.actor, "pk", None) != user.pk:
        raise EditError("Only the household's owner can change the account.")
    return user


def _once(user, kind: str) -> None:
    """Allow one `kind` of link per user every few minutes."""
    if not cache.add(f"callie-link:{kind}:{user.pk}", True, timeout=RESEND_AFTER):
        raise EditError(WAIT)


def _send(template: str, email: str, context: dict) -> None:
    get_adapter().render_mail(template, email, context).send()


def _site(path: str) -> str:
    return f"{settings.SITE_URL}{path}"


@asks_first(callie_tools)
async def change_login_email(ctx: RunContext[CallieDeps], new_email: str) -> Step:
    """Change the login email. Callie sends a link to the new address and the change happens
    when the user opens it. The user confirms first."""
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
    )

    def change():
        user = check()
        _once(user, "email")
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
        _once(user, "reset")
        uid, key = user_pk_to_url_str(user), default_token_generator.make_token(user)
        path = reverse("account_reset_password_from_key", kwargs={"uidb36": uid, "key": key})
        context = {"user": user, "password_reset_url": _site(path), "uid": uid, "key": key}
        _send("account/email/password_reset_key", user.email, context)
        return user.email

    email = await service(send)
    return Step(summary=f"Sent a password reset link to {email}", changed=["account"], data={})


def _confirmed_with_password(ctx: RunContext[CallieDeps]) -> bool:
    """In the app, the user's yes came with a password check. Over MCP, the agent's call is
    the yes."""
    if ctx.deps.agent and ctx.deps.work is None:
        return True
    work = ctx.deps.work
    pending = (work.run.pending_confirmation or {}) if work else {}
    return bool(pending.get("approved") and pending.get("reauthenticated"))


@asks_first(callie_tools)
async def delete_account(ctx: RunContext[CallieDeps]) -> Step:
    """Delete the user's account and their household: saved plans and recipes, the calendar,
    shopping and prep progress, and the rotation. It can't be undone. The user confirms first,
    with their password in the app."""

    def check():
        return _owner(ctx), household_phrase(ctx.deps.household)

    user, phrase = await service(check)
    ask(
        ctx,
        f"Delete your account and {phrase}? Saved plans and recipes, the calendar, shopping and "
        "prep progress, and the rotation all go. This can't be undone.",
        password=True,
    )
    if not _confirmed_with_password(ctx):
        raise Refusal(NEEDS_PASSWORD, "The user has to confirm with their password in the app.")
    await sync_to_async(delete_user)(user)
    return Step(summary="Deleted the account", changed=["account"], data={})
