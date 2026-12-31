"""Guided setup routes: steps derive from real project state."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.agent_engagements import AgentEngagement
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation, Message
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.agent_engagements.playbook import PLAYBOOK_VERSION
from backend.modules.permissions import add_member
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration


def _setup(client: TestClient, project: Project) -> dict:
    response = client.get(f"/api/projects/{project.id}/setup")
    assert response.status_code == 200, response.text
    return response.json()


def _status(state: dict) -> dict[str, str]:
    return {step["key"]: step["status"] for step in state["steps"]}


def test_fresh_project_has_every_step_todo(admin_client: TestClient, project: Project) -> None:
    state = _setup(admin_client, project)
    assert state["engagement_id"] is None
    assert state["goal"] is None
    assert state["agent_choice"] is None
    assert [step["key"] for step in state["steps"]] == [
        "goal",
        "agent",
        "data",
        "first_app",
        "team",
    ]
    assert set(_status(state).values()) == {"todo"}
    assert state["complete"] is False
    assert state["data_map_ready"] is False
    assert state["pending_input_requests"] == 0
    assert state["signup_goal"] is None
    assert isinstance(state["plan_tier"], str)
    assert state["seats_used"] >= 0


def test_disconnected_source_does_not_complete_data_step(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name="Prices",
        credentials_encrypted="",
        status="disconnected",
    )
    db_session.add(connector)
    db_session.commit()
    assert _status(_setup(admin_client, project))["data"] == "todo"
    connector.status = "active"
    db_session.add(connector)
    db_session.commit()
    assert _status(_setup(admin_client, project))["data"] == "done"


def test_goal_starts_the_engagement_and_records_intake(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    response = admin_client.put(
        f"/api/projects/{project.id}/setup/goal", json={"goal": "  Weekly order report  "}
    )
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["goal"] == "Weekly order report"
    assert _status(state)["goal"] == "done"
    engagement = db_session.get(AgentEngagement, state["engagement_id"])
    assert engagement is not None
    assert engagement.playbook_version == PLAYBOOK_VERSION
    intake = next(stage for stage in engagement.stages if stage["key"] == "intake")
    assert "Weekly order report" in intake["notes"]

    changed = admin_client.put(
        f"/api/projects/{project.id}/setup/goal", json={"goal": "Daily order report"}
    ).json()
    assert changed["engagement_id"] == state["engagement_id"]
    db_session.refresh(engagement)
    assert engagement.goal == "Daily order report"
    intake = next(stage for stage in engagement.stages if stage["key"] == "intake")
    assert "Weekly order report" in intake["notes"] and "Daily order report" in intake["notes"]


def test_goal_validation(admin_client: TestClient, project: Project) -> None:
    path = f"/api/projects/{project.id}/setup/goal"
    assert admin_client.put(path, json={"goal": "   "}).status_code == 422
    assert admin_client.put(path, json={"goal": "x" * 20_001}).status_code == 422
    assert admin_client.put(path, json={}).status_code == 422


def test_agent_choice_needs_a_goal_first(admin_client: TestClient, project: Project) -> None:
    path = f"/api/projects/{project.id}/setup/agent"
    assert admin_client.put(path, json={"agent_choice": "coding_agent"}).status_code == 409
    admin_client.put(f"/api/projects/{project.id}/setup/goal", json={"goal": "Report"})
    assert admin_client.put(path, json={"agent_choice": "robot"}).status_code == 422
    state = admin_client.put(path, json={"agent_choice": "coding_agent"}).json()
    assert state["agent_choice"] == "coding_agent"
    # A recorded preference is not a connection: the step waits for the person's own AI.
    assert _status(state)["agent"] == "todo"


def test_steps_follow_project_state(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id, project_id=project.id, user_id=admin_user.id
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.add_all(
        [
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                role="user",
                content="Report",
            ),
            ConnectorConfig(
                tenant_id=project.tenant_id,
                project_id=project.id,
                connector_type="coingecko",
                display_name="Prices",
                credentials_encrypted="",
                config_json={},
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="order",
                display_name="Order",
            ),
            AppWorkspace(tenant_id=project.tenant_id, project_id=project.id, name="Orders app"),
        ]
    )
    teammate = _create_user(db_session, email="teammate@x.test")
    add_member(db_session, project_id=project.id, user_id=teammate.id, role="viewer")
    db_session.commit()
    admin_client.put(f"/api/projects/{project.id}/setup/goal", json={"goal": "Report"})
    state = admin_client.put(
        f"/api/projects/{project.id}/setup/agent", json={"agent_choice": "built_in"}
    ).json()
    assert set(_status(state).values()) == {"done"}
    assert state["complete"] is True
    assert state["data_map_ready"] is True
    team = next(step for step in state["steps"] if step["key"] == "team")
    assert team["detail"] == "2 members"


def test_an_uploaded_document_alone_completes_the_data_step(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    deleted = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Old notes",
        source_path="old.txt",
        deleted_at=utcnow(),
    )
    db_session.add(deleted)
    db_session.commit()
    assert _status(_setup(admin_client, project))["data"] == "todo"

    db_session.add(
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Shop list",
            source_path="shops.pdf",
        )
    )
    db_session.commit()
    state = _setup(admin_client, project)
    assert _status(state)["data"] == "done"
    # Data in the Library does not by itself mean the Data Map is organized.
    assert state["data_map_ready"] is False


def test_archived_app_does_not_count(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    db_session.add(
        AppWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Old app",
            archived_at=utcnow(),
        )
    )
    db_session.commit()
    assert _status(_setup(admin_client, project))["first_app"] == "todo"


def test_signup_goal_and_pending_cards(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    db_session.add(
        SelfServeSignup(
            email="founder@x.test",
            email_domain="x.test",
            display_name="Founder",
            company="Acme",
            role="Owner",
            team_size="1-10",
            country_code="US",
            intended_workflow="Turn our order spreadsheets into a dashboard",
            terms_version="2026-01",
            terms_accepted_at=utcnow(),
            token_hash="a" * 64,
            expires_at=utcnow(),
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    )
    db_session.commit()
    admin_client.post(
        f"/api/projects/{project.id}/input-requests",
        json={"kind": "free_text", "title": "What is an order?"},
    )
    state = _setup(admin_client, project)
    assert state["signup_goal"] == "Turn our order spreadsheets into a dashboard"
    assert state["pending_input_requests"] == 1
