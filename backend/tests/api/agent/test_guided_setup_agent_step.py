"""The setup checklist's agent step belongs to the person reading it.

One person connecting Claude through Lodge's MCP sign-in, creating an API key
or talking to the built-in agent does not connect their teammates. Grants run
through the real OAuth flow (register, consent, code exchange, revoke).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthGrant, OAuthRefreshToken
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import revoke_api_key
from backend.modules.permissions.members import add_member
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    approve,
    authorize_params,
    connect,
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
    pkce_pair,
    register,
    session_headers,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)


def _agent_step(client: TestClient, person: User, project: Project) -> dict:
    response = client.get(f"/api/projects/{project.id}/setup", headers=session_headers(person))
    assert response.status_code == 200, response.text
    state = response.json()
    step = next(step for step in state["steps"] if step["key"] == "agent")
    return {**step, "connections": state["agent_connections"], "choice": state["agent_choice"]}


def _team(db_session: Session) -> tuple[User, User, Project]:
    """Two people in one project: ``owner`` created it, ``teammate`` was added."""

    owner = make_user(db_session)
    teammate = make_user(db_session)
    project = make_project(db_session, owner)
    add_member(db_session, project_id=project.id, user_id=teammate.id, role="editor")
    db_session.commit()
    return owner, teammate, project


def _revoke(client: TestClient, client_id: str, token: str) -> None:
    response = client.post("/api/oauth/revoke", data={"client_id": client_id, "token": token})
    assert response.status_code == 200, response.text


def test_one_persons_mcp_connection_does_not_connect_their_teammate(
    client: TestClient, db_session: Session
) -> None:
    owner, teammate, project = _team(db_session)
    assert _agent_step(client, owner, project)["status"] == "todo"
    assert _agent_step(client, teammate, project)["status"] == "todo"

    connect(client, owner, project)

    mine = _agent_step(client, owner, project)
    assert mine["status"] == "done"
    assert mine["detail"] == "chat_assistant"
    assert mine["connections"] == ["chat_assistant"]
    theirs = _agent_step(client, teammate, project)
    assert theirs["status"] == "todo"
    assert theirs["detail"] is None
    assert theirs["connections"] == []


def test_the_projects_recorded_choice_does_not_complete_anyones_step(
    client: TestClient, db_session: Session
) -> None:
    owner, teammate, project = _team(db_session)
    headers = session_headers(owner)
    assert (
        client.put(
            f"/api/projects/{project.id}/setup/goal", json={"goal": "Report"}, headers=headers
        ).status_code
        == 200
    )
    recorded = client.put(
        f"/api/projects/{project.id}/setup/agent",
        json={"agent_choice": "chat_assistant"},
        headers=headers,
    )
    assert recorded.status_code == 200, recorded.text
    assert recorded.json()["agent_choice"] == "chat_assistant"

    for person in (owner, teammate):
        step = _agent_step(client, person, project)
        assert step["choice"] == "chat_assistant"
        assert step["status"] == "todo"


def test_a_tenant_wide_connection_covers_the_project(
    client: TestClient, db_session: Session
) -> None:
    owner, teammate, project = _team(db_session)
    connect(client, teammate, None)

    assert _agent_step(client, teammate, project)["status"] == "done"
    assert _agent_step(client, owner, project)["status"] == "todo"


def test_a_revoked_connection_is_todo_again(client: TestClient, db_session: Session) -> None:
    owner, _, project = _team(db_session)
    tokens = connect(client, owner, project)
    assert _agent_step(client, owner, project)["status"] == "done"

    _revoke(client, tokens["client_id"], tokens["refresh_token"])

    assert _agent_step(client, owner, project)["status"] == "todo"


def test_a_connection_limited_to_another_project_does_not_count(
    client: TestClient, db_session: Session
) -> None:
    owner, _, project = _team(db_session)
    elsewhere = make_project(db_session, owner)
    connect(client, owner, elsewhere)

    assert _agent_step(client, owner, elsewhere)["status"] == "done"
    assert _agent_step(client, owner, project)["status"] == "todo"


def test_an_approval_whose_code_was_never_redeemed_does_not_count(
    client: TestClient, db_session: Session
) -> None:
    owner, _, project = _team(db_session)
    registered = register(client)
    _, challenge = pkce_pair()
    approve(client, owner, project, authorize_params(registered["client_id"], challenge))

    assert db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == owner.id)).one()
    assert _agent_step(client, owner, project)["status"] == "todo"


def test_a_connection_whose_refresh_token_expired_does_not_count(
    client: TestClient, db_session: Session
) -> None:
    owner, _, project = _team(db_session)
    connect(client, owner, project)
    assert _agent_step(client, owner, project)["status"] == "done"

    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == owner.id)).one()
    for token in db_session.exec(
        select(OAuthRefreshToken).where(OAuthRefreshToken.grant_id == grant.id)
    ):
        token.expires_at = utcnow() - timedelta(minutes=1)
        db_session.add(token)
    db_session.commit()

    assert _agent_step(client, owner, project)["status"] == "todo"


def test_an_api_key_counts_only_for_the_person_who_made_it_for_this_project(
    client: TestClient, db_session: Session
) -> None:
    owner, teammate, project = _team(db_session)
    elsewhere = make_project(db_session, owner)
    issue_key(db_session, owner, ["read:projects"], project_ids=[elsewhere.id])
    issue_key(db_session, owner, ["read:projects"], project_ids=None)
    assert _agent_step(client, owner, project)["status"] == "todo"

    issue_key(db_session, owner, ["read:projects"], project_ids=[project.id])

    mine = _agent_step(client, owner, project)
    assert mine["status"] == "done"
    assert mine["connections"] == ["coding_agent"]
    assert _agent_step(client, teammate, project)["status"] == "todo"


def test_a_revoked_api_key_is_todo_again(client: TestClient, db_session: Session) -> None:
    owner, _, project = _team(db_session)
    issue_key(db_session, owner, ["read:projects"], project_ids=[project.id])
    assert _agent_step(client, owner, project)["status"] == "done"

    key = db_session.exec(select(ApiKey).where(ApiKey.user_id == owner.id)).one()
    revoke_api_key(db_session, key_id=key.id, actor_id=owner.id)
    db_session.commit()

    assert _agent_step(client, owner, project)["status"] == "todo"


def _conversation(
    db_session: Session, person: User, project: Project, *, wrote: bool
) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id, project_id=project.id, user_id=person.id, title="Orders"
    )
    db_session.add(conversation)
    db_session.flush()
    if wrote:
        db_session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="user",
                content="Build the weekly order report",
            )
        )
    db_session.commit()
    return conversation


def test_talking_to_the_built_in_agent_counts_for_that_person_only(
    client: TestClient, db_session: Session
) -> None:
    owner, teammate, project = _team(db_session)
    _conversation(db_session, owner, project, wrote=False)
    assert _agent_step(client, owner, project)["status"] == "todo"

    _conversation(db_session, owner, project, wrote=True)

    mine = _agent_step(client, owner, project)
    assert mine["status"] == "done"
    assert mine["connections"] == ["built_in"]
    assert _agent_step(client, teammate, project)["status"] == "todo"


def test_the_step_names_the_projects_preferred_ai_when_the_person_has_several(
    client: TestClient, db_session: Session
) -> None:
    owner, _, project = _team(db_session)
    _conversation(db_session, owner, project, wrote=True)
    connect(client, owner, project)
    headers = session_headers(owner)
    client.put(f"/api/projects/{project.id}/setup/goal", json={"goal": "Report"}, headers=headers)

    assert _agent_step(client, owner, project)["detail"] == "built_in"
    client.put(
        f"/api/projects/{project.id}/setup/agent",
        json={"agent_choice": "chat_assistant"},
        headers=headers,
    )

    step = _agent_step(client, owner, project)
    assert step["connections"] == ["built_in", "chat_assistant"]
    assert step["detail"] == "chat_assistant"
