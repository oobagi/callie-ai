"""Account services. Views, Callie's tools, and connected agents all call these."""

import datetime
import secrets

from allauth.account.models import EmailAddress
from allauth.utils import generate_unique_username
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.utils import timezone

from catalog.models import Equipment, OwnedEquipment
from planning.models import TemplateMeal
from planning.services.batches import PlanValidationError

from .models import ONBOARDING_DONE, Household, HouseholdMember
from .onboarding import OnboardingAnswers, Step, Theme

EMAIL_TAKEN = "An account with this email already exists."


# Each household column and the onboarding answer it stores.
HOUSEHOLD_COLUMNS = {
    "household_name": "name",
    "timezone": "timezone",
    "units": "units",
    "goals": "goals",
    "meals": "meals",
    "snacks": "snacks",
    "diet": "diet",
    "allergens": "allergens",
    "dislikes": "dislikes",
    "cuisines": "cuisines",
    "cuisine_notes": "cuisine_notes",
    "cook_days": "cook_days",
    "effort": "effort",
    "repeat_tolerance": "repeat_tolerance",
    "leftovers": "leftovers",
}
HOUSEHOLD_KEYS = tuple(HOUSEHOLD_COLUMNS)
# Answers that live outside the household row.
PEOPLE = "people"
EQUIPMENT = "equipment"


def _dump(entries):
    """JSON-ready list, keeping None (unanswered) apart from [] (explicit none)."""
    if entries is None:
        return None
    return [e if isinstance(e, str | int) else e.model_dump(mode="json") for e in entries]


@transaction.atomic
def create_account(answers: OnboardingAnswers, email: str, password: str, *, name: str = ""):
    """Create the user, their household, and its eater profiles from onboarding answers.

    The first person in `answers.people` is the account holder (`is_owner`). Raises
    `ValidationError` for a taken email or a weak password. A second call with the same
    email, even a concurrent one, never creates a second account.
    """
    User = get_user_model()
    email = User.objects.normalize_email(email).strip().lower()
    user = User(email=email, first_name=name.strip()[:150])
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
    EmailAddress.objects.create(user=user, email=email, primary=True, verified=False)

    next_step = answers.next_step(done={Step.ACCOUNT})
    household = Household.objects.create(
        owner=user,
        **_household_values(answers, HOUSEHOLD_KEYS),
        onboarding_step=next_step or ONBOARDING_DONE,
        onboarding_completed_at=None if next_step else timezone.now(),
    )
    HouseholdMember.objects.bulk_create(
        HouseholdMember(
            household=household, is_owner=index == 0, position=index, **_member_values(person)
        )
        for index, person in enumerate(answers.people)
    )
    if answers.equipment:
        _set_equipment(household, answers.equipment)
    return user


def _household_values(answers: OnboardingAnswers, keys) -> dict:
    """Household column values for the given answer keys."""
    values = {}
    for key in keys:
        value = getattr(answers, key)
        if key in {"effort", "repeat_tolerance"}:
            value = value or ""
        elif isinstance(value, list):
            value = _dump(value)
        values[HOUSEHOLD_COLUMNS[key]] = value
    return values


def _member_values(person) -> dict:
    return {
        "name": person.name,
        "portion_size": person.portion_size,
        "diet": _dump(person.diet),
        "allergens": _dump(person.allergens),
        "dislikes": _dump(person.dislikes),
    }


def _set_equipment(household, slugs):
    OwnedEquipment.objects.filter(household=household).delete()
    OwnedEquipment.objects.bulk_create(
        OwnedEquipment(household=household, equipment=item)
        for item in Equipment.objects.filter(slug__in=slugs or [])
    )


# --- Settings -----------------------------------------------------------------------------------


def household_answers(household) -> tuple[OnboardingAnswers, list[int]]:
    """The household's saved settings as onboarding answers, plus each person's member id.

    Settings reuse the onboarding step forms, so the same validation applies. `member_ids[i]`
    is the profile behind `answers.people[i]`; the owner comes first.
    """
    members = list(household.members.order_by("-is_owner", "position", "id"))
    data = {key: getattr(household, column) for key, column in HOUSEHOLD_COLUMNS.items()}
    data.update(
        effort=household.effort or None,
        repeat_tolerance=household.repeat_tolerance or None,
        people=[
            {
                "name": m.name,
                "portion_size": m.portion_size,
                "diet": m.diet,
                "allergens": m.allergens,
                "dislikes": m.dislikes,
            }
            for m in members
        ],
        equipment=list(
            OwnedEquipment.objects.filter(household=household)
            .order_by("equipment__name")
            .values_list("equipment__slug", flat=True)
        ),
        completed_steps=[step.value for step in Step if step is not Step.ACCOUNT],
    )
    return OnboardingAnswers.model_validate(data), [m.pk for m in members]


@transaction.atomic
def save_settings(household, answers: OnboardingAnswers, keys, member_ids=None):
    """Save the given answer keys from `answers` to the household, all or nothing.

    `keys` are answer names: household columns, `"people"`, or `"equipment"`. For people,
    `member_ids` lines up with `answers.people`: an id updates that profile, None adds one.
    Ids come from `household_answers`, so another household's profile is never touched.
    """
    household = Household.objects.select_for_update().get(pk=household.pk)
    keys = set(keys)
    columns = _household_values(answers, keys & set(HOUSEHOLD_KEYS))
    if columns:
        for column, value in columns.items():
            setattr(household, column, value)
        household.save(update_fields=list(columns))
    if EQUIPMENT in keys:
        _set_equipment(household, answers.equipment)
    if PEOPLE in keys:
        _save_people(household, answers.people, member_ids or [])
        rebuild_open_plans(household)
    return household


def _save_people(household, people, member_ids):
    members = {m.pk: m for m in household.members.select_for_update()}
    for position, person in enumerate(people):
        member_id = member_ids[position] if position < len(member_ids) else None
        if member_id is None:
            HouseholdMember.objects.create(
                household=household, position=position, **_member_values(person)
            )
            continue
        member = members.get(member_id)
        if member is None:  # removed in another tab, or not this household's
            raise HouseholdMember.DoesNotExist
        for field, value in _member_values(person).items():
            setattr(member, field, value)
        member.position = position
        member.save()


@transaction.atomic
def remove_member(household, member_id) -> HouseholdMember:
    """Remove an eater profile. The owner's own profile can't be removed.

    The profile drops off every meal it was on. Raises `HouseholdMember.DoesNotExist` for
    another household's id and `ValidationError` for the owner, or when the person is the only
    eater of a meal in an upcoming plan or a saved plan (which the rotation may place later).
    """
    member = household.members.select_for_update().get(pk=member_id)
    if member.is_owner:
        raise ValidationError("You can't remove your own profile.", code="owner")
    only_eater = ValidationError(
        f"{member.name} is the only eater on some meals. Change those meals first.",
        code="only_eater",
    )
    if _only_eater_in_saved_plans(household, member):
        raise only_eater
    member.delete()
    try:
        rebuild_open_plans(household)
    except PlanValidationError as error:  # some meal had only this person; roll back
        raise only_eater from error
    return member


def _only_eater_in_saved_plans(household, member) -> bool:
    """True when `member` is the only eater of a meal in a saved plan (including archived and
    hidden 1-day plans, which rotation rows point at). Unsaved drafts are left out. A servings
    override keeps a meal valid with no eaters, so those don't count."""
    return (
        TemplateMeal.objects.filter(
            template__household=household,
            template__is_draft=False,
            servings_override__isnull=True,
        )
        .annotate(eater_count=Count("eaters"))
        .filter(eater_count=1, eaters=member)
        .exists()
    )


def rebuild_open_plans(household) -> None:
    """Rebuild prep and shopping for dated plans that haven't ended yet.

    Eaters and portion sizes set servings, so a change to people moves batch amounts. Plans
    whose dates have all passed keep what was cooked. Raises `PlanValidationError`.
    """
    from planning.models import PlanState
    from planning.services.prep import rebuild_prep
    from planning.services.shopping import rebuild_shopping
    from rotation.services.weeks import household_today

    today = household_today(household)
    plans = household.meal_plans.filter(state=PlanState.UPCOMING).order_by("start_date", "pk")
    for plan in plans:
        if plan.end_date >= today:
            rebuild_prep(plan)
            rebuild_shopping(plan)


def set_theme(household, theme: Theme) -> None:
    Household.objects.filter(pk=household.pk).update(theme=Theme(theme))


EMAIL_CHANGE_DAYS = 3
_EMAIL_CHANGE_SALT = "accounts.email-change"


def _email_change_key(user) -> str:
    return f"email-change:{user.pk}"


def pending_email(user) -> str | None:
    """The address the user asked to change to and hasn't confirmed yet.

    It lives in the cache, not in allauth's EmailAddress table, so it can't be used to log in
    or reset the password until the link in that inbox is opened.
    """
    pending = cache.get(_email_change_key(user))
    return pending["email"] if pending else None


def start_email_change(user, email: str) -> str:
    """Hold `email` as the user's pending login email and return the token for its link.

    A newer request replaces an older one, so only the latest link works.
    """
    nonce = secrets.token_urlsafe(8)
    cache.set(
        _email_change_key(user),
        {"email": email, "nonce": nonce},
        timeout=EMAIL_CHANGE_DAYS * 24 * 60 * 60,
    )
    return email_change_token(user)


def email_change_token(user) -> str | None:
    """The token for the pending change's link, or None when nothing is pending."""
    pending = cache.get(_email_change_key(user))
    if not pending:
        return None
    payload = {"user": user.pk, "email": pending["email"], "nonce": pending["nonce"]}
    return signing.dumps(payload, salt=_EMAIL_CHANGE_SALT)


def read_email_change(token: str):
    """The (user, new email) a link is for, or None if it's bad, old, or replaced."""
    try:
        data = signing.loads(
            token, salt=_EMAIL_CHANGE_SALT, max_age=datetime.timedelta(days=EMAIL_CHANGE_DAYS)
        )
    except signing.BadSignature:
        return None
    user = get_user_model().objects.filter(pk=data.get("user"), is_active=True).first()
    if user is None:
        return None
    pending = cache.get(_email_change_key(user))
    if not pending or (pending["email"], pending["nonce"]) != (data["email"], data["nonce"]):
        return None
    return user, data["email"]


def finish_email_change(token: str) -> bool:
    """Make the link's address the user's login email and drop the old one.

    False when the link is bad, old, replaced, or the address now belongs to another account
    (without saying whose).
    """
    found = read_email_change(token)
    if found is None:
        return False
    user, email = found
    User = get_user_model()
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        taken = (
            User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists()
            or EmailAddress.objects.filter(email__iexact=email).exclude(user=user).exists()
        )
        cache.delete(_email_change_key(user))
        if taken:
            return False
        user.email = email
        user.save(update_fields=["email"])
        EmailAddress.objects.filter(user=user).delete()
        EmailAddress.objects.create(user=user, email=email, primary=True, verified=True)
    return True
