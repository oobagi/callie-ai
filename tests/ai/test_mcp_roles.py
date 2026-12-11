"""`/mcp` with household roles (#210): an agent acts with its connecting user's role."""

import secrets
from datetime import timedelta

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from accounts.models import AgentScope, ConnectedAgent, Household, Membership, Role
from ai.mcp import server as mcp_server
from ai.tools import CallieDeps, Step, reads
from planning.models import MealPlan, PlanChange
from planning.services.edits import ChangeServings, apply_edit
from tests.ai.test_mcp import RESOURCE, call, give_token, rpc, tool_list
from tests.helpers import sample_plan

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def site(settings):
    settings.MCP_RESOURCE_URL = RESOURCE
    settings.SITE_URL = "http://localhost:8000"
    cache.clear()  # rate-limit counters
    yield
    cache.clear()


@pytest.fixture
def sp(monkeypatch):
    """The sample plan, served with one read tool and one plan edit."""
    plan = sample_plan()
    toolset: FunctionToolset[CallieDeps] = FunctionToolset()

    @reads(toolset)
    async def read_plan(ctx: RunContext[CallieDeps]) -> Step:
        """Read the plan."""
        return Step(summary="Read the plan", data={"household": ctx.deps.household.name})

    @toolset.tool
    async def change_servings(ctx: RunContext[CallieDeps], servings: int) -> Step:
        """Change the rice bowl's servings."""

        def edit():
            row = MealPlan.objects.get(pk=plan.plan.pk)
            op = ChangeServings(plan.meals["rice_600"], servings)
            apply_edit(row, op, row.revision, ctx.deps.edit_actor())

        await sync_to_async(edit)()
        return Step(summary=f"Changed servings to {servings}", changed=["plan"])

    monkeypatch.setattr(mcp_server, "callie_tools", toolset)
    return plan


def member_token(household, user, role):
    """A write token for an agent tied to `household` and used by a member. Only Owners can
    connect agents in the app, so this stands in for a role changed since."""
    Membership.objects.create(user=user, household=household, role=role)
    app = Application.objects.create(
        name="Member agent",
        client_type="public",
        authorization_grant_type="authorization-code",
        redirect_uris="http://127.0.0.1/cb",
        registration_source="dcr",
    )
    ConnectedAgent.objects.create(
        household=household, application=app, name=app.name, scope=AgentScope.WRITE
    )
    raw = secrets.token_urlsafe(32)
    AccessToken.objects.create(
        user=user,
        application=app,
        token=raw,
        scope="read write",
        resource=[RESOURCE],
        expires=timezone.now() + timedelta(hours=1),
    )
    return raw


def make_user(name):
    return get_user_model().objects.create_user(name, f"{name}@example.com")


def test_an_adults_agent_can_write(client, sp):
    token = member_token(sp.household, make_user("ada"), Role.ADULT)
    assert "change_servings" in tool_list(client, token)
    assert call(client, token, "change_servings", {"servings": 3})["isError"] is False
    assert PlanChange.objects.get().actor.username == "ada"


def test_a_childs_agent_only_reads(client, sp):
    token = member_token(sp.household, make_user("kit"), Role.CHILD)
    assert set(tool_list(client, token)) == {"read_plan"}
    assert call(client, token, "change_servings", {"servings": 3})["isError"] is True
    assert not PlanChange.objects.exists()


def test_a_removed_members_agent_is_refused(client, sp):
    user = make_user("ada")
    token = member_token(sp.household, user, Role.ADULT)
    Membership.objects.filter(user=user).delete()
    assert rpc(client, token, "tools/list").status_code == 401


def test_an_owner_who_joins_elsewhere_cant_reach_their_household_by_agent(client, sp):
    owner = sp.household.owner
    token = give_token(owner)
    assert call(client, token, "read_plan")["isError"] is False
    other = Household.objects.create(owner=make_user("other"), name="Others")
    Membership.objects.create(user=owner, household=other, role=Role.ADULT)
    assert rpc(client, token, "tools/list").status_code == 401
    Membership.objects.filter(user=owner).delete()  # leaving brings the agent back
    assert call(client, token, "read_plan")["isError"] is False
