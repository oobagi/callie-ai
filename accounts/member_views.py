"""Settings Members and the invite link (docs/accounts.md#roles).

Owner only: invite, revoke an invite, change a role, remove a member. Any member: Leave. The
accept page at /invite/<token>/ is public; joining needs the invited, verified email signed in.
"""

from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.core import ratelimit
from allauth.core.internal import ratelimit as ratelimit_impl
from allauth.decorators import rate_limit
from allauth.utils import build_absolute_uri
from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from . import households
from .account_views import household_phrase
from .households import InviteError
from .models import Household, Membership, Role
from .scoping import Action, current_household, current_role, get_household

ROLE_CHOICES = [
    (Role.ADULT.value, "Adult", "Plans, recipes, shopping, settings, and Callie"),
    (Role.CHILD.value, "Child", "Sees the plan and recipes. Checks off shopping and prep."),
]
WAIT_TO_RESEND = "Link already sent. Wait a few minutes before sending another."
# Invite sends per IP, on top of the per-household limits in households.create_invite. Kept here
# with allauth's limiter, not in ACCOUNT_RATE_LIMITS, so it holds without a settings change.
INVITE_SEND_RATES = {"invite_send": "20/h/ip"}
TOO_MANY_FROM_HERE = "Too many invites sent from this network. Try again in an hour."


def _members_url() -> str:
    return reverse("accounts:settings") + "#group-members"


class InviteForm(forms.Form):
    email = forms.EmailField(label="Email")
    role = forms.ChoiceField(choices=[(v, label) for v, label, _ in ROLE_CHOICES])

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()


class InviteSignupForm(forms.Form):
    """A new login for the invited address. The email comes from the invite, not the form."""

    name = forms.CharField(label="Your name", max_length=150)
    password = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput)

    def __init__(self, *args, email="", **kwargs):
        super().__init__(*args, **kwargs)
        self.email = email

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password"):
            user = get_user_model()(email=self.email, first_name=cleaned.get("name", ""))
            try:
                validate_password(cleaned["password"], user)
            except ValidationError as error:
                self.add_error("password", error)
        return cleaned


def send_invite(request, invite, token) -> None:
    """Email the invite link from the app's normal sender."""
    url = build_absolute_uri(request, reverse("accounts:invite", args=[token]))
    context = {
        "inviter": request.user.get_full_name() or request.user.email,
        "household_phrase": household_phrase(invite.household),
        "role": Role(invite.role).label,
        "invite_url": url,
        "days": households.INVITE_DAYS,
    }
    get_adapter(request).send_mail("accounts/email/invite", invite.email, context)


# --- Settings ----------------------------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def settings_invite(request):
    """Invite someone by email as an Adult (the default) or a Child."""
    household = get_household(request, Action.MANAGE)
    email = request.user.email
    if not households.email_verified(request.user, email):
        # Invites go out under the Owner's name, so their own address must be confirmed first.
        if request.method == "POST":
            if _send_verification(request, request.user, email):
                messages.success(request, f"Link sent to {email}")
            else:
                messages.error(request, WAIT_TO_RESEND)
            return redirect("accounts:settings_invite")
        return render(
            request,
            "settings/invite.html",
            {"nav_section": "settings", "title": "Invite someone", "unverified": True},
        )
    form = InviteForm(request.POST or None, initial={"role": Role.ADULT.value})
    status = 200
    if request.method == "POST":
        if form.is_valid() and not _invite_send_allowed(request):
            form.add_error("email", TOO_MANY_FROM_HERE)
        elif form.is_valid():
            try:
                invite, token = households.create_invite(
                    household, request.user, form.cleaned_data["email"], form.cleaned_data["role"]
                )
            except InviteError as error:
                form.add_error("email", str(error))
            else:
                send_invite(request, invite, token)
                messages.success(request, f"Invite sent to {invite.email}")
                return redirect(_members_url())
        if form.errors:
            messages.error(request, "Couldn't send. Check Email.")
            status = 400
    role = form["role"].value() or Role.ADULT.value
    return render(
        request,
        "settings/invite.html",
        {
            "nav_section": "settings",
            "title": "Invite someone",
            "form": form,
            "errors": form.errors,
            "role_choices": [(v, label, hint, v == role) for v, label, hint in ROLE_CHOICES],
        },
        status=status,
    )


@login_required
@require_POST
def settings_invite_revoke(request, invite_id):
    household = get_household(request, Action.MANAGE)
    invite = households.revoke_invite(household, invite_id)
    messages.success(request, f"Invite to {invite.email} cancelled")
    return redirect(_members_url())


@login_required
@require_POST
def settings_member_role(request, member_id):
    household = get_household(request, Action.MANAGE)
    try:
        membership = households.change_role(household, member_id, request.POST.get("role"))
    except InviteError:
        raise Http404 from None
    name = membership.user.get_full_name() or membership.user.email
    messages.success(request, f"{name} is now {Role(membership.role).label.lower()}")
    return redirect(_members_url())


@login_required
@require_POST
def settings_member_remove(request, member_id):
    household = get_household(request, Action.MANAGE)
    membership = households.remove_member(household, member_id)
    name = membership.user.get_full_name() or membership.user.email
    messages.success(request, f"{name} removed")
    return redirect(_members_url())


@login_required
@require_POST
def settings_leave(request):
    """Leave the household this login joined. Back to their own household, if they have one."""
    household = get_household(request, Action.VIEW)
    if not households.leave_household(request.user):
        raise Http404  # an Owner can't leave their own household
    messages.success(request, f"You left {household_phrase(household)}")
    if Household.objects.filter(owner=request.user).exists():
        return redirect("planning:planner")
    return redirect("accounts:settings")


# --- Accept ------------------------------------------------------------------------------------


def _invite_send_allowed(request) -> bool:
    return bool(
        ratelimit_impl.consume(
            request, app="accounts.invites", action="invite_send", config=INVITE_SEND_RATES
        )
    )


def _send_verification(request, user, email) -> bool:
    """Email allauth's confirm link for the login's address, at most every few minutes."""
    if not ratelimit.consume(request, action="confirm_email", key=email.lower()):
        return False
    address = EmailAddress.objects.filter(user=user, email__iexact=email).first()
    if address is None:
        address = EmailAddress.objects.create(user=user, email=email, primary=True)
    address.send_confirmation(request)
    return True


def _invite_state(request, invite) -> str:
    """Which version of the page to show."""
    if households.invite_problem(invite):
        return "invalid"
    user = request.user
    if not user.is_authenticated:
        return "visitor"
    if user.email.lower() != invite.email:
        return "wrong_email"
    if not households.email_verified(user, invite.email):
        return "unverified"
    if invite.household.owner_id == user.pk or current_household(request) == invite.household:
        return "already"
    if current_role(request) in (Role.ADULT, Role.CHILD):
        return "member_elsewhere"
    if Membership.objects.filter(household__owner=user).exists():
        return "owner_with_members"
    return "ready"


@rate_limit(action="signup")
@require_http_methods(["GET", "POST"])
def invite(request, token):
    """The link in the invite email. Says who invited you to what, then joins on your yes.

    Visitors log in (and come back here) or make a login for the invited address. A login that
    owns a household is told it stays saved while they're away.
    """
    found = households.find_invite(token)
    state = _invite_state(request, found)
    signup = InviteSignupForm(
        request.POST if request.POST.get("action") == "signup" else None,
        email=found.email if found else "",
    )
    status = 200
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "signup" and state == "visitor":
            if signup.is_valid():
                try:
                    user = households.create_login_for_invite(
                        found, signup.cleaned_data["password"], signup.cleaned_data["name"]
                    )
                except ValidationError as error:
                    signup.add_error(None, error)
                else:
                    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                    return redirect(request.path)
            status = 400
        elif action == "verify" and state == "unverified":
            if _send_verification(request, request.user, found.email):
                messages.success(request, f"Link sent to {found.email}")
            else:
                messages.error(request, WAIT_TO_RESEND)
            return redirect(request.path)
        elif action == "join" and state == "ready":
            try:
                households.accept_invite(request.user, token)
            except InviteError as error:
                messages.error(request, str(error))
                return redirect(request.path)
            messages.success(request, f"You joined {household_phrase(found.household)}")
            return redirect("planning:planner")
        else:
            status = 400
    owned = (
        Household.objects.filter(owner=request.user).first()
        if request.user.is_authenticated
        else None
    )
    return render(
        request,
        "accounts/invite.html",
        {
            "invite": found,
            "state": state,
            "problem": households.invite_problem(found),
            "household_phrase": household_phrase(found.household) if found else "",
            "inviter": (found.invited_by.get_full_name() or found.invited_by.email)
            if found and found.invited_by
            else "",
            "role": Role(found.role).label.lower() if found else "",
            "owned_phrase": household_phrase(owned) if owned else "",
            "signup": signup,
            "owner_with_members": households.OWNER_WITH_MEMBERS,
            "login_url": f"{reverse('account_login')}?next={request.path}",
        },
        status=status if state != "invalid" else 404,
    )
