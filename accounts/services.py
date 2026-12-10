"""Account services. Views, Callie's tools, and connected agents all call these."""

from allauth.account.models import EmailAddress
from allauth.utils import generate_unique_username
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from catalog.models import Equipment, OwnedEquipment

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
    another household's id and `ValidationError` for the owner.
    """
    member = household.members.select_for_update().get(pk=member_id)
    if member.is_owner:
        raise ValidationError("You can't remove your own profile.", code="owner")
    member.delete()
    return member


def set_theme(household, theme: Theme) -> None:
    Household.objects.filter(pk=household.pk).update(theme=Theme(theme))


def pending_email(user) -> EmailAddress | None:
    """The address the user asked to change to and hasn't confirmed yet."""
    return (
        EmailAddress.objects.filter(user=user, primary=False, verified=False).order_by("pk").last()
    )


@transaction.atomic
def start_email_change(request, user, email: str) -> EmailAddress:
    """Send a confirmation link to `email`. The login email changes once it's opened
    (`finish_email_change`); until then the current one keeps working. A newer request
    replaces an older pending one."""
    EmailAddress.objects.filter(user=user, primary=False).exclude(email__iexact=email).delete()
    return EmailAddress.objects.add_email(request, user, email, confirm=True)


def finish_email_change(email_address: EmailAddress) -> bool:
    """Make a newly confirmed address the user's login email and drop the old one.

    Runs on allauth's `email_confirmed` signal. An address another account already uses is
    dropped instead, without saying whose it is.
    """
    if email_address.primary:
        return False
    user = email_address.user
    User = get_user_model()
    with transaction.atomic():
        if User.objects.filter(email__iexact=email_address.email).exclude(pk=user.pk).exists():
            email_address.delete()
            return False
        email_address.set_as_primary()
        EmailAddress.objects.filter(user=user).exclude(pk=email_address.pk).delete()
    return True
