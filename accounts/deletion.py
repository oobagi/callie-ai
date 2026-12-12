"""Account deletion (docs/accounts.md#account-deletion). The Delete account page (#70u) and the
account tool call `delete_account` after the user confirms and has signed in recently; this
module doesn't check either.

The steps run in the Accounts order:

1. Cancel the household's pending AI runs and turn its rotation off. A member's login also
   cancels the runs it started in the household it joined; that household stays. This commits
   on its own, so a running job sees the cancel at its next check, and the placement task sees
   the rotation off.
2. Revoke the user's sessions and connected agents.
3. Delete the user. Their household and every household-private record go with it, by each
   foreign key's on_delete. Shared seed recipes stay.

Locks follow the AI save path (run row, then household) so a plan finishing its save can't
deadlock with a delete. Step 1 takes no household lock: `cancel_run` locks each run row and
waits for a save in progress. Steps 2 and 3 run in one transaction that holds the household row
lock, which `start_run` also takes, so no new AI run can start before the delete. Under it,
only queued and paused runs are cancelled (no worker is saving those). A run that starts in
the tiny gap between the steps usually writes nothing: once its row is gone the job stops at its
next check, and its final save finds no row (`ai.work`). If it reaches its save while the delete
holds the household lock, Postgres may cancel the delete as a deadlock; the account stays and a
retry finishes it.
"""

from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from ai.models import GenerationRun, RunState
from ai.runs import cancel_run
from rotation.models import Rotation

from .connected_agents import revoke_all_connected_agents
from .models import Household

# Runs `cancel_run` can still stop. Ready and later runs are finished; their rows just go.
CANCELLABLE = [RunState.QUEUED, RunState.RUNNING, RunState.WAITING]
# Runs no worker holds, safe to cancel under the household lock.
NOT_RUNNING = [RunState.QUEUED, RunState.WAITING]


def delete_account(user) -> None:
    """Delete `user`, their household, and its private records, in the Accounts order."""
    household = Household.objects.filter(owner=user).first()
    with transaction.atomic():
        cancel_runs_started_by(user)
        if household is not None:
            cancel_household_runs(household)
            turn_rotation_off(household)
    with transaction.atomic():
        if household is not None:
            _lock(household)
            cancel_household_runs(household, NOT_RUNNING)  # queued since step 1
        revoke_sessions(user)
        revoke_all_connected_agents(user)
        user.delete()


def _lock(household: Household) -> None:
    Household.objects.select_for_update().filter(pk=household.pk).first()


def cancel_household_runs(household: Household, states=CANCELLABLE) -> int:
    """Cancel the runs of `household` in `states` that aren't already cancelling.
    Queued and paused runs end now and their jobs are cancelled; a running one stops at its
    next check. Returns how many runs it asked to stop."""
    runs = list(household.ai_runs.filter(state__in=states, cancel_requested=False))
    for run in runs:
        cancel_run(run)
    return len(runs)


def cancel_runs_started_by(user) -> int:
    """Cancel the AI runs `user` started that haven't finished, in any household. A member's
    runs in a shared household would otherwise go on with no one behind them."""
    runs = list(
        GenerationRun.objects.filter(actor=user, state__in=CANCELLABLE, cancel_requested=False)
    )
    for run in runs:
        cancel_run(run)
    return len(runs)


def turn_rotation_off(household: Household) -> None:
    """Turn the household's rotation off so nothing new lands.

    Stands in for #44's `rotation.services.edits.turn_off`, which isn't on main yet; switch to
    it once #44 merges.
    """
    Rotation.objects.filter(household=household, is_on=True).update(
        is_on=False, updated_at=timezone.now()
    )


def revoke_sessions(user) -> int:
    """Delete every server session signed in as `user`, on any device. Returns how many."""
    user_id = str(user.pk)
    keys = [
        session.pk
        for session in Session.objects.iterator()
        if session.get_decoded().get(SESSION_KEY) == user_id
    ]
    deleted, _ = Session.objects.filter(pk__in=keys).delete()
    return deleted
