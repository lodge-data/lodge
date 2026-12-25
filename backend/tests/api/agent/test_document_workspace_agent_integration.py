from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.communications.conversations import Conversation
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project

pytestmark = pytest.mark.usefixtures("async_redis")


def _workspace(db_session: Session, project: Project) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Editable transcript",
        materialized_text="Draft text",
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def test_conversation_can_seed_document_workspace(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _workspace(db_session, project)

    res = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
            "mode": "build",
        },
    )

    assert res.status_code == 201
    body = res.json()
    assert body["seeded_workspace_kind"] == "document_workspace"
    assert body["seeded_workspace_id"] == str(workspace.id)

    # /seed returns the load payload: empty tabs (no materialization
    # yet) plus the seed pair so the frontend can POST /tabs to open
    # the seeded workspace as the first tab.
    seed = admin_client.get(f"/api/research/conversations/{body['id']}/seed")
    assert seed.status_code == 200
    payload = seed.json()
    assert payload["tabs"] == []
    assert payload["active_tab_id"] is None
    assert payload["seed"] == {
        "workspace_kind": "document_workspace",
        "workspace_id": str(workspace.id),
    }


def test_document_workspace_tab_persists_and_snapshots_are_allowed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Opening a workspace as a tab + pushing a snapshot work end-to-end."""
    workspace = _workspace(db_session, project)
    conv = Conversation(
        project_id=project.id,
        user_id=project.owner_id,
        title="Doc workspace chat",
    )
    db_session.add(conv)
    db_session.commit()
    db_session.refresh(conv)

    res = admin_client.post(
        f"/api/research/conversations/{conv.id}/tabs",
        json={
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert len(body["tabs"]) == 1
    assert body["tabs"][0]["workspace_kind"] == "document_workspace"
    assert body["tabs"][0]["workspace_id"] == str(workspace.id)
    assert body["active_tab_id"] == body["tabs"][0]["id"]

    snap = admin_client.post(
        "/api/workspace-snapshots",
        json={
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
            "state": {"workspace_id": str(workspace.id)},
            "conversation_id": str(conv.id),
        },
    )
    assert snap.status_code == 201

    listed = admin_client.get(
        "/api/workspace-snapshots",
        params={
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
        },
    )
    assert listed.status_code == 200
    assert listed.json()[0]["workspace_kind"] == "document_workspace"
