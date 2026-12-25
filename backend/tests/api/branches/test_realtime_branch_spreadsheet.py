"""Branch-boundary regression coverage for spreadsheet realtime sidecar calls."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.communications.realtime_connections import RealtimeConnection
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.usefixtures("async_redis")


def test_branch_spreadsheet_realtime_sidecar_calls_restore_token_scope(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    branch: ProjectBranch = create_project_branch(
        db_session,
        project=project,
        name="Realtime spreadsheet branch",
        actor_id=project.owner_id,
    )
    db_session.commit()
    with selected_branch_scope(branch.id):
        workspace = SpreadsheetWorkspace(
            project_id=project.id,
            project_branch_id=branch.id,
            name="Branch realtime sheet",
            state_json={
                "sheetOrder": ["sheet1"],
                "sheets": {
                    "sheet1": {
                        "id": "sheet1",
                        "name": "Sheet1",
                        "cellData": {"0": {"0": {"v": "branch seed"}}},
                    }
                },
            },
        )
        db_session.add(workspace)
        db_session.commit()
        workspace_id = workspace.id

    session_res = admin_client.post(
        "/api/realtime/sessions",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
        json={
            "asset_kind": "spreadsheet_workspace",
            "asset_id": str(workspace_id),
            "doc_key": "workbook",
            "mode": "write",
        },
    )

    assert session_res.status_code == 200, session_res.text
    body = session_res.json()
    assert str(branch.id) in body["hocuspocus_name"]

    # The sidecar does not forward browser branch headers. Internal routes must
    # restore the signed token's branch scope themselves.
    authenticate = admin_client.post(
        "/api/internal/realtime/authenticate", json={"token": body["token"]}
    )
    assert authenticate.status_code == 200, authenticate.text
    assert authenticate.json()["collab_document_id"] == body["collab_document_id"]

    load = admin_client.post(
        f"/api/internal/realtime/documents/{body['collab_document_id']}/load",
        json={"token": body["token"]},
    )
    assert load.status_code == 200, load.text
    assert load.json()["materialized_json"]["sheets"]["sheet1"]["cellData"]["0"]["0"] == {
        "v": "branch seed"
    }

    store = admin_client.post(
        f"/api/internal/realtime/documents/{body['collab_document_id']}/store",
        json={
            "token": body["token"],
            "ydoc_state_hex": "00dd",
            "materialized_json": {
                "sheetOrder": ["sheet1"],
                "sheets": {
                    "sheet1": {
                        "id": "sheet1",
                        "name": "Sheet1",
                        "cellData": {"0": {"0": {"v": "branch edit"}}},
                    }
                },
            },
        },
    )
    assert store.status_code == 200, store.text

    audit = admin_client.post(
        f"/api/internal/realtime/documents/{body['collab_document_id']}/audit",
        json={
            "token": body["token"],
            "verb": "realtime.connection.join",
            "socket_id": "branch-spreadsheet-socket",
            "clients_count": 1,
        },
    )
    assert audit.status_code == 200, audit.text

    connection = db_session.exec(
        select(RealtimeConnection).where(
            RealtimeConnection.socket_id == "branch-spreadsheet-socket"
        )
    ).one()
    assert connection.collab_document_id == uuid.UUID(body["collab_document_id"])

    with selected_branch_scope(branch.id):
        branch_workspace = db_session.get(SpreadsheetWorkspace, workspace_id)
        assert branch_workspace is not None
        db_session.refresh(branch_workspace)
        assert (
            branch_workspace.state_json["sheets"]["sheet1"]["cellData"]["0"]["0"]["v"]
            == "branch edit"
        )
        join_event = db_session.exec(
            select(DomainEvent).where(
                DomainEvent.verb == "realtime.connection.join",
                DomainEvent.asset_id == workspace_id,
            )
        ).one()
        assert join_event.project_branch_id == branch.id
