"""Connection decision cards validate the connection for every actor."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.agent_input_requests import AgentInputRequest
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration


def _create(session: Session, project: Project, body: dict, requester_id: uuid.UUID) -> dict:
    # Existing connection cards remain answerable after new cards are retired.
    row = AgentInputRequest(
        tenant_id=project.tenant_id,
        project_id=project.id,
        requested_via="session",
        requested_by_user_id=requester_id,
        **body,
    )
    session.add(row)
    session.commit()
    return {"id": str(row.id)}


def test_connect_answer_requires_the_connection_to_exist(
    admin_client: TestClient, db_session: Session, project: Project, admin_user
) -> None:
    card = _create(
        db_session,
        project,
        {"kind": "connect", "title": "Connect prices", "connector_type": "coingecko"},
        admin_user.id,
    )
    path = f"/api/projects/{project.id}/input-requests/{card['id']}/answer"
    answer = {"answer": {"connected": True, "connector_type": "coingecko"}}
    assert admin_client.post(path, json=answer).status_code == 422
    wrong = {
        "answer": {
            "connected": True,
            "connector_type": "google_drive",
            "connector_id": str(uuid.uuid4()),
        }
    }
    assert admin_client.post(path, json=wrong).status_code == 422
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name="Prices",
        credentials_encrypted="",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    # An existing same-type connection cannot prove that this card was completed.
    assert admin_client.post(path, json=answer).status_code == 422
    answer["answer"]["connector_id"] = str(uuid.uuid4())
    assert admin_client.post(path, json=answer).status_code == 422
    answer["answer"]["connector_id"] = str(connector.id)
    connector.status = "disconnected"
    db_session.add(connector)
    db_session.commit()
    assert admin_client.post(path, json=answer).status_code == 422
    connector.status = "active"
    db_session.add(connector)
    db_session.commit()
    response = admin_client.post(path, json=answer)
    assert response.status_code == 200, response.text
    assert response.json()["answer"]["connector_id"] == str(connector.id)


def test_scheduled_connection_card_requires_unattended_access(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_user,
) -> None:
    from starlette.exceptions import HTTPException

    from backend.core.connectors.security import accounts

    card = _create(
        db_session,
        project,
        {
            "kind": "connect",
            "title": "Connect prices",
            "connector_type": "coingecko",
            "payload": {"require_background": True},
        },
        admin_user.id,
    )
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        credentials_encrypted="",
    )
    db_session.add(connector)
    db_session.commit()
    calls: list[bool] = []

    def check_access(session, connection, *, actor_id, background=False):
        assert connection.id == connector.id
        assert actor_id is not None
        calls.append(background)
        if background:
            raise HTTPException(status_code=403, detail="unattended use is disabled")

    monkeypatch.setattr(accounts, "require_credential_release", check_access)
    response = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={
            "answer": {
                "connected": True,
                "connector_type": "coingecko",
                "connector_id": str(connector.id),
            }
        },
    )
    assert response.status_code == 422
    assert calls == [False, True]


def test_connection_card_requires_the_requesting_persons_access(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_user,
) -> None:
    from starlette.exceptions import HTTPException

    from backend.core.connectors.security import accounts

    card = _create(
        db_session,
        project,
        {"kind": "connect", "title": "Connect prices", "connector_type": "coingecko"},
        admin_user.id,
    )
    requester = _create_user(db_session, email="requester@example.test")
    row = db_session.get(AgentInputRequest, uuid.UUID(card["id"]))
    assert row is not None
    row.requested_by_user_id = requester.id
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        credentials_encrypted="",
    )
    db_session.add(row)
    db_session.add(connector)
    db_session.commit()

    def check_access(session, connection, *, actor_id, background=False):
        if actor_id == requester.id:
            raise HTTPException(status_code=403, detail="not shared with requester")

    monkeypatch.setattr(accounts, "require_credential_release", check_access)
    response = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={
            "answer": {
                "connected": True,
                "connector_type": "coingecko",
                "connector_id": str(connector.id),
            }
        },
    )
    assert response.status_code == 422
    db_session.refresh(row)
    assert row.status == "pending"


def test_connection_card_requires_service_requester_unattended_access(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_user,
) -> None:
    from starlette.exceptions import HTTPException

    from backend.core.connectors.security import accounts

    card = _create(
        db_session,
        project,
        {"kind": "connect", "title": "Connect prices", "connector_type": "coingecko"},
        admin_user.id,
    )
    row = db_session.get(AgentInputRequest, uuid.UUID(card["id"]))
    assert row is not None
    row.requested_by_user_id = None
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        credentials_encrypted="",
    )
    db_session.add(row)
    db_session.add(connector)
    db_session.commit()
    calls = []

    def check_access(session, connection, *, actor_id, background=False):
        calls.append((actor_id, background))
        if actor_id is None:
            raise HTTPException(status_code=403, detail="unattended use is disabled")

    monkeypatch.setattr(accounts, "require_credential_release", check_access)
    response = admin_client.post(
        f"/api/projects/{project.id}/input-requests/{card['id']}/answer",
        json={
            "answer": {
                "connected": True,
                "connector_type": "coingecko",
                "connector_id": str(connector.id),
            }
        },
    )
    assert response.status_code == 422
    assert calls[-1] == (None, True)
    db_session.refresh(row)
    assert row.status == "pending"
