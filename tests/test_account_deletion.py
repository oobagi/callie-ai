"""Account deletion (#70d): the Accounts order, AI runs, the rotation, sessions, connected
agents, and what stays. Models are PydanticAI's TestModel; nothing reaches a provider."""

import datetime
import threading
import time
from datetime import timedelta

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.sessions.models import Session
from django.db import connection
from django.db.models.signals import post_delete
from django.test import Client
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application
from procrastinate.contrib.django.models import ProcrastinateJob

from accounts import deletion
from accounts.deletion import delete_account
from accounts.models import AgentScope, ConnectedAgent, Household, HouseholdMember
from ai import work
from ai.agents import make_agent
from ai.models import GenerationRun, RunKind, RunState
from ai.requests import PlanRequest
from ai.runs import start_run
from ai.work import Outcome, execute_run
from catalog.models import Recipe, RecipeVersion
from catalog.services.recipes import RecipeChanges, create_private_version
from planning.models import CookingBatch, Meal, MealPlan, PlanTemplate, ShoppingItem
from planning.services.batches import rebuild_batches
from rotation.models import Rotation
from rotation.services.placement import place_rotation_weeks
from tests.helpers import sample_plan

REQUEST = PlanRequest(days=3, meals=["dinner"], prompt="Quick dinners")
MONDAY = datetime.date(2026, 12, 7)


@pytest.fixture(autouse=True)
def empty_queue(request):
    """Transactional tests don't flush procrastinate's unmanaged tables, so clear them."""
    yield
    if request.node.get_closest_marker("django_db"):
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE procrastinate_jobs, procrastinate_workers CASCADE")


@pytest.fixture
def runner(monkeypatch):
    """Install a runner for every kind. Returns a setter: `runner(async_fn)`."""

    def install(fn):
        for kind in RunKind.values:
            monkeypatch.setitem(work.RUNNERS, kind, fn)
        return fn

    return install


def make_household(name):
    user = get_user_model().objects.create_user(username=name, email=f"{name}@example.com")
    household = Household.objects.create(owner=user, name=name, timezone="America/Los_Angeles")
    HouseholdMember.objects.create(household=household, name=name, is_owner=True)
    return household


def connect_agent(household, token):
    application = Application.objects.create(
        name="Claude",
        client_type=Application.CLIENT_PUBLIC,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris="http://127.0.0.1:6274/oauth/callback",
    )
    ConnectedAgent.objects.create(
        household=household, application=application, name="Claude", scope=AgentScope.WRITE
    )
    AccessToken.objects.create(
        user=household.owner,
        application=application,
        token=token,
        expires=timezone.now() + timedelta(hours=1),
        scope="read write",
    )


@pytest.mark.django_db
def test_steps_run_in_the_accounts_order(monkeypatch):
    home = make_household("home")
    rotation = Rotation.objects.create(household=home, is_on=True, started_on=MONDAY)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    GenerationRun.objects.filter(pk=run.pk).update(state=RunState.RUNNING)  # a worker has it
    steps = []

    real_sessions = deletion.revoke_sessions
    real_agents = deletion.revoke_all_connected_agents

    def sessions(user):
        # Jobs are cancelled and the rotation is off before anything is revoked.
        cancelled = GenerationRun.objects.get(pk=run.pk).cancel_requested
        rotation_on = Rotation.objects.get(pk=rotation.pk).is_on
        steps.append(("sessions", cancelled, rotation_on))
        return real_sessions(user)

    def agents(user):
        steps.append("agents")
        return real_agents(user)

    def household_deleted(sender, instance, **kwargs):
        steps.append("household deleted")

    monkeypatch.setattr(deletion, "revoke_sessions", sessions)
    monkeypatch.setattr(deletion, "revoke_all_connected_agents", agents)
    post_delete.connect(household_deleted, sender=Household)
    try:
        delete_account(home.owner)
    finally:
        post_delete.disconnect(household_deleted, sender=Household)
    assert steps == [("sessions", True, False), "agents", "household deleted"]


@pytest.mark.django_db(transaction=True)
def test_running_generation_is_cancelled_and_writes_nothing(runner):
    home, other = make_household("home"), make_household("other")
    theirs = start_run(other, RunKind.NEW_PLAN, REQUEST)
    saved = []

    async def deleted_mid_run(run_work):
        await run_work.run_agent(make_agent("test-plan", plan=True), "Plan dinners")
        await sync_to_async(delete_account)(home.owner)
        return Outcome(save=saved.append)

    runner(deleted_mid_run)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    execute_run(run.pk)
    assert saved == []
    assert not GenerationRun.objects.filter(pk=run.pk).exists()
    assert not PlanTemplate.objects.exists()
    # The other household's queued run and its job are untouched.
    theirs.refresh_from_db()
    assert (theirs.state, theirs.cancel_requested) == (RunState.QUEUED, False)
    assert ProcrastinateJob.objects.get(pk=theirs.job_id).status == "todo"


@pytest.mark.django_db(transaction=True)
def test_delete_during_a_plan_save_doesnt_deadlock(runner):
    """A worker saving a draft holds the run row and then needs the household; the delete must
    take them in the same order."""
    home = make_household("home")
    saving = threading.Event()

    def slow_save(run):
        saving.set()
        time.sleep(0.3)  # the delete reaches its locks meanwhile
        PlanTemplate.objects.create(household=home, days=1, is_draft=True)

    async def finishes(run_work):
        return Outcome(save=slow_save)

    runner(finishes)
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    errors = []

    def worker():
        try:
            execute_run(run.pk)
        except Exception as error:  # noqa: BLE001 - surfaced below
            errors.append(error)
        finally:
            connection.close()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert saving.wait(5)
    delete_account(home.owner)
    thread.join(10)
    assert not thread.is_alive(), "the worker never finished"
    assert errors == []
    assert not Household.objects.exists()
    assert not PlanTemplate.objects.exists()


@pytest.mark.django_db
def test_queued_runs_are_cancelled_with_their_jobs(runner):
    called = []

    async def never(run_work):
        called.append(True)
        return Outcome()

    runner(never)
    home = make_household("home")
    run = start_run(home, RunKind.NEW_PLAN, REQUEST)
    delete_account(home.owner)
    assert ProcrastinateJob.objects.get(pk=run.job_id).status == "cancelled"
    execute_run(run.pk)  # even if a worker had already taken the job
    assert called == []
    assert not GenerationRun.objects.exists()


@pytest.mark.django_db
def test_runs_are_cancelled_before_the_delete_even_if_queued_late(monkeypatch):
    home = make_household("home")
    late = []
    real_off = deletion.turn_rotation_off

    def off_then_queue(household):
        real_off(household)
        # A run queued after the first cancel, before the delete takes the household lock.
        late.append(start_run(household, RunKind.NEW_PLAN, REQUEST))

    monkeypatch.setattr(deletion, "turn_rotation_off", off_then_queue)
    delete_account(home.owner)
    assert ProcrastinateJob.objects.get(pk=late[0].job_id).status == "cancelled"


@pytest.mark.django_db
def test_household_deletion_turns_the_rotation_off():
    home, other = make_household("home"), make_household("other")
    Rotation.objects.create(household=home, is_on=True, started_on=MONDAY)
    Rotation.objects.create(household=other, is_on=True, started_on=MONDAY)
    deletion.turn_rotation_off(home)
    assert not Rotation.objects.get(household=home).is_on
    assert Rotation.objects.get(household=other).is_on
    delete_account(home.owner)
    assert list(Rotation.objects.values_list("household", "is_on")) == [(other.pk, True)]
    assert place_rotation_weeks() == []  # nothing lands for the deleted household


@pytest.mark.django_db
def test_sessions_are_revoked_on_every_device():
    home, other = make_household("home"), make_household("other")
    phone, laptop, theirs = Client(), Client(), Client()
    phone.force_login(home.owner)
    laptop.force_login(home.owner)
    theirs.force_login(other.owner)
    assert deletion.revoke_sessions(home.owner) == 2
    left = [session.get_decoded()[SESSION_KEY] for session in Session.objects.all()]
    assert left == [str(other.owner.pk)]


@pytest.mark.django_db
def test_connected_agents_are_revoked():
    home, other = make_household("home"), make_household("other")
    connect_agent(home, "home-token")
    connect_agent(other, "other-token")
    delete_account(home.owner)
    assert list(AccessToken.objects.values_list("token", flat=True)) == ["other-token"]
    assert list(ConnectedAgent.objects.values_list("household", flat=True)) == [other.pk]
    assert ConnectedAgent.objects.get().revoked_at is None


@pytest.mark.django_db
def test_private_records_go_and_seeds_and_other_households_stay():
    sp = sample_plan()
    home = sp.household
    bowl = sp.versions["chicken-rice-bowl"]
    private = create_private_version(
        home, bowl, RecipeChanges(title="Our bowl", ingredients=[], steps=[])
    )
    # A meal on the private version, so its RESTRICT links go in the same delete.
    Meal.objects.filter(plan=sp.plan, recipe_version=bowl).update(recipe_version=private)
    rebuild_batches(sp.plan)
    assert CookingBatch.objects.filter(recipe_version=private).exists()
    start_run(home, RunKind.NEW_PLAN, REQUEST)
    Rotation.objects.create(household=home, is_on=True, started_on=MONDAY)

    other = make_household("other")
    their_plan = PlanTemplate.objects.create(household=other, name="Theirs", days=1)
    their_run = start_run(other, RunKind.NEW_PLAN, REQUEST)
    Rotation.objects.create(household=other, is_on=True, started_on=MONDAY)
    shared_versions = set(RecipeVersion.objects.filter(household=None).values_list("pk", flat=True))
    shared_recipes = set(Recipe.objects.filter(owner=None).values_list("pk", flat=True))
    assert shared_versions and shared_recipes

    owner_pk = home.owner_id
    delete_account(home.owner)

    assert not get_user_model().objects.filter(pk=owner_pk).exists()
    assert not Household.objects.filter(pk=home.pk).exists()
    for model in (HouseholdMember, PlanTemplate, MealPlan, ShoppingItem, GenerationRun, Rotation):
        assert not model.objects.filter(household=home.pk).exists(), model.__name__
    assert not CookingBatch.objects.filter(plan__household=home.pk).exists()
    assert not RecipeVersion.objects.filter(pk=private.pk).exists()
    # Shared seed recipes stay.
    assert set(RecipeVersion.objects.filter(household=None).values_list("pk", flat=True)) == (
        shared_versions
    )
    assert set(Recipe.objects.filter(owner=None).values_list("pk", flat=True)) == shared_recipes
    # The other household is untouched.
    assert PlanTemplate.objects.filter(pk=their_plan.pk).exists()
    their_run.refresh_from_db()
    assert (their_run.state, their_run.cancel_requested) == (RunState.QUEUED, False)
    assert Rotation.objects.get(household=other).is_on
    assert HouseholdMember.objects.filter(household=other).count() == 1


@pytest.mark.django_db
def test_user_without_a_household_is_deleted():
    user = get_user_model().objects.create_user(username="solo", email="solo@example.com")
    Client().force_login(user)
    delete_account(user)
    assert not get_user_model().objects.filter(pk=user.pk).exists()
    assert not Session.objects.exists()
