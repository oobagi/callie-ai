"""Move a household to the demo AI plan, or back to the free trial (docs/ai.md#limits).

    python manage.py grant_demo_ai --email <address>
    python manage.py grant_demo_ai --user-id <id>
    python manage.py grant_demo_ai --user-id <id> --revoke

`--email` finds the user by an address allauth has verified for them and refuses anything else.
`--user-id` is for an account the operator already checked. On production run it through
`scripts/prod-manage.sh` (docs/deploy.md#demo-ai-access). Output names only IDs, never the email.
"""

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import AIPlan, Household


class Command(BaseCommand):
    help = "Give a household the demo AI limits (5 plans and $2 of chat a week), or take them back."

    def add_arguments(self, parser):
        who = parser.add_mutually_exclusive_group(required=True)
        who.add_argument("--email", help="An email address allauth has verified for the user.")
        who.add_argument("--user-id", type=int, help="The user's ID.")
        parser.add_argument(
            "--revoke", action="store_true", help="Put the household back on the free trial."
        )

    def handle(self, *args, email=None, user_id=None, revoke=False, **options):
        user = self._user(email, user_id)
        plan = AIPlan.TRIAL if revoke else AIPlan.DEMO
        with transaction.atomic():
            household = Household.objects.select_for_update().filter(owner=user).first()
            if household is None:
                raise CommandError(f"User {user.pk} has no household.")
            household.ai_plan = plan
            household.save(update_fields=["ai_plan"])
        self.stdout.write(f"Household {household.pk} (user {user.pk}) is now on {plan.label}.")

    def _user(self, email, user_id):
        if user_id is not None:
            user = get_user_model().objects.filter(pk=user_id).first()
            if user is None:
                raise CommandError(f"No user with ID {user_id}.")
            return user
        address = (
            EmailAddress.objects.filter(email__iexact=email.strip(), verified=True)
            .select_related("user")
            .first()
        )
        if address is None:
            raise CommandError("No user has verified that email address. Nothing changed.")
        return address.user
