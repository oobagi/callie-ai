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
from .onboarding import OnboardingAnswers, Step

EMAIL_TAKEN = "An account with this email already exists."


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
        name=answers.household_name,
        timezone=answers.timezone,
        units=answers.units,
        goals=_dump(answers.goals),
        meals=_dump(answers.meals),
        snacks=answers.snacks,
        diet=_dump(answers.diet),
        allergens=_dump(answers.allergens),
        dislikes=_dump(answers.dislikes),
        cuisines=_dump(answers.cuisines),
        cuisine_notes=answers.cuisine_notes,
        cook_days=_dump(answers.cook_days),
        effort=answers.effort or "",
        repeat_tolerance=answers.repeat_tolerance or "",
        leftovers=answers.leftovers,
        onboarding_step=next_step or ONBOARDING_DONE,
        onboarding_completed_at=None if next_step else timezone.now(),
    )
    HouseholdMember.objects.bulk_create(
        HouseholdMember(
            household=household,
            name=person.name,
            portion_size=person.portion_size,
            is_owner=index == 0,
            position=index,
            diet=_dump(person.diet),
            allergens=_dump(person.allergens),
            dislikes=_dump(person.dislikes),
        )
        for index, person in enumerate(answers.people)
    )
    if answers.equipment:
        OwnedEquipment.objects.bulk_create(
            OwnedEquipment(household=household, equipment=item)
            for item in Equipment.objects.filter(slug__in=answers.equipment)
        )
    return user
