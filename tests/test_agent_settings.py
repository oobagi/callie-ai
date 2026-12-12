"""Settings: Use your own agent and Connected agents, with Revoke (#67)."""

from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from asgiref.sync import sync_to_async
from django.test import Client
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application
from pydantic_ai import RunContext

from accounts.connected_agents import connect_agent
from accounts.deletion import delete_account
from accounts.models import ConnectedAgent
from accounts.onboarding import OnboardingAnswers
from accounts.services import create_account
from ai.tools import CallieDeps, Step
from planning.models import PlanChange
from planning.services.edits import ChangeServings, apply_edit
from tests.ai import test_mcp as mcp
from tests.ai.test_mcp import RESOURCE, call, give_token, rpc

pytestmark = pytest.mark.django_db

# Fixtures shared with the /mcp tests.
site = mcp.site
sp = mcp.sp
fake_tools = mcp.fake_tools

SETTINGS = "/settings/"
AGENTS = "/settings/agents/"


@pytest.fixture
def owner(sp):
    return sp.household.owner


@pytest.fixture
def stranger(db):
    return create_account(OnboardingAnswers(), "other@example.com", "plum-kettle-49")


def revoke_url(agent):
    return f"/settings/agents/{agent.pk}/revoke/"


def agent_named(name):
    return ConnectedAgent.objects.get(name=name)


def test_lists_only_this_households_live_agents(client, owner, stranger):
    give_token(owner, name="Claude", scope="read write")
    give_token(owner, name="ChatGPT", scope="read")
    give_token(stranger, name="Stranger bot")
    give_token(owner, name="Old agent")
    ConnectedAgent.objects.filter(name="Old agent").update(revoked_at=timezone.now())
    client.force_login(owner)
    for url in (SETTINGS, AGENTS):
        page = client.get(url).content.decode()
        assert "Connected agents" in page
        assert "Claude" in page and "Read and write · Connected today" in page
        assert "ChatGPT" in page and "Read only · Connected today" in page
        assert "Stranger bot" not in page and "Old agent" not in page
        assert "No connected agents" not in page


def test_shows_when_each_agent_was_last_used(client, owner):
    give_token(owner, name="Claude")
    give_token(owner, name="ChatGPT")
    now = timezone.now()
    ConnectedAgent.objects.filter(name="Claude").update(last_used_at=now)
    # The page shows dates in the household's time zone, which can be a day behind UTC.
    old = (now - timedelta(days=30)).astimezone(ZoneInfo(owner.household.timezone))
    ConnectedAgent.objects.filter(name="ChatGPT").update(last_used_at=old)
    client.force_login(owner)
    page = client.get(AGENTS).content.decode()
    assert "Read and write · Used today" in page
    assert f"Used {old:%b} {old.day}" in page


def test_agent_names_are_escaped(client, owner):
    give_token(owner, name="<b>Claude</b>")
    client.force_login(owner)
    page = client.get(AGENTS).content.decode()
    assert "&lt;b&gt;Claude&lt;/b&gt;" in page
    assert "<b>Claude</b>" not in page


def test_empty_state_explains_how_to_connect(client, owner):
    client.force_login(owner)
    overview = client.get(SETTINGS).content.decode()
    assert "No connected agents" in overview
    assert "Claude or ChatGPT" in overview
    assert f'href="{AGENTS}"' in overview  # How to connect
    page = client.get(AGENTS).content.decode()
    assert "No connected agents" in page
    assert RESOURCE in page  # the server URL to paste
    assert "Settings → Connectors → Add custom connector" in page


def test_revoke_makes_the_next_mcp_call_fail(client, owner, stranger):
    token = give_token(owner, name="Claude")
    other = give_token(stranger, name="Claude")
    assert rpc(Client(), token, "tools/list").status_code == 200
    client.force_login(owner)
    response = client.post(revoke_url(agent_named_for(owner)), {"next": SETTINGS})
    assert response.status_code == 302 and response["Location"] == SETTINGS
    assert rpc(Client(), token, "tools/list").status_code == 401
    assert not AccessToken.objects.filter(user=owner).exists()
    assert agent_named_for(owner).revoked_at is not None
    # The other household's token for a client of the same name still works.
    assert rpc(Client(), other, "tools/list").status_code == 200
    assert agent_named_for(stranger).revoked_at is None
    page = client.get(SETTINGS).content.decode()
    assert "Claude revoked" in page and "No connected agents" in page


def agent_named_for(user):
    return ConnectedAgent.objects.get(household__owner=user)


def test_cannot_revoke_another_households_agent(client, owner, stranger):
    other = give_token(stranger, name="Theirs")
    client.force_login(owner)
    assert client.post(revoke_url(agent_named("Theirs"))).status_code == 404
    assert rpc(Client(), other, "tools/list").status_code == 200
    assert agent_named("Theirs").revoked_at is None


def test_revoke_is_post_only_with_csrf(owner):
    token = give_token(owner, name="Claude")
    agent = agent_named("Claude")
    client = Client(enforce_csrf_checks=True)
    client.force_login(owner)
    assert client.get(revoke_url(agent)).status_code == 405
    assert client.post(revoke_url(agent)).status_code == 403
    assert rpc(Client(), token, "tools/list").status_code == 200


def test_revoke_ignores_an_offsite_next(client, owner):
    give_token(owner, name="Claude")
    client.force_login(owner)
    response = client.post(revoke_url(agent_named("Claude")), {"next": "https://evil.example/"})
    assert response["Location"] == AGENTS


def test_revoking_twice_is_a_no_op_with_the_same_message(client, owner):
    give_token(owner, name="Claude")
    agent = agent_named("Claude")
    client.force_login(owner)
    first = client.post(revoke_url(agent), {"next": SETTINGS}, follow=True)
    revoked_at = agent_named("Claude").revoked_at
    second = client.post(revoke_url(agent), {"next": SETTINGS}, follow=True)  # double click
    assert first.status_code == second.status_code == 200
    assert "Claude revoked" in second.content.decode()
    assert agent_named("Claude").revoked_at == revoked_at


def test_signed_out_users_go_to_login(client, owner):
    give_token(owner, name="Claude")
    assert client.get(AGENTS).status_code == 302
    assert client.post(revoke_url(agent_named("Claude"))).status_code == 302
    assert agent_named("Claude").revoked_at is None


def test_connecting_again_after_revoke_lists_it_again(client, owner):
    give_token(owner, name="Claude")
    agent = agent_named("Claude")
    client.force_login(owner)
    client.post(revoke_url(agent))
    connect_agent(owner, Application.objects.get(pk=agent.application_id), "read")
    assert "Read only · Connected" in client.get(AGENTS).content.decode()


def test_history_keeps_the_agents_name_after_revoke_in_settings(client, owner, sp, fake_tools):
    """Scenario 11: History still names the agent once it is revoked from Settings."""

    @fake_tools.tool
    async def change_saved_servings(ctx: RunContext[CallieDeps], servings: int) -> Step:
        """Change servings on the saved plan."""

        def edit():
            template = sp.template.__class__.objects.get(pk=sp.template.pk)
            meal = template.meals.first()
            apply_edit(
                template, ChangeServings(meal, servings), template.revision, ctx.deps.edit_actor()
            )

        await sync_to_async(edit)()
        return Step(summary=f"Changed servings to {servings}", changed=["plan"])

    token = give_token(owner, name="Claude Desktop")
    assert call(Client(), token, "change_saved_servings", {"servings": 5})["isError"] is False
    client.force_login(owner)
    client.post(revoke_url(agent_named("Claude Desktop")))
    assert rpc(Client(), token, "tools/list").status_code == 401
    change = PlanChange.objects.filter(template=sp.template).latest("pk")
    assert change.agent == "Claude Desktop"
    page = client.get(f"/plans/{sp.template.pk}/").content.decode()
    assert "Claude Desktop (connected agent)" in page


def test_after_account_deletion_the_list_is_empty(owner):
    give_token(owner, name="Claude")
    give_token(owner, name="ChatGPT")
    delete_account(owner)
    assert not ConnectedAgent.objects.exists()
    assert not AccessToken.objects.exists()
