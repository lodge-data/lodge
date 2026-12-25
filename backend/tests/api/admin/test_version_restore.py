"""Integration tests for the admin-gated restore endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.security.sql_safety import build_data_table_name
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_datatable(db_session: Session, project: Project, *, suffix: str) -> DataTable:
    pg_name = build_data_table_name(project.id, suffix)
    with schema_owner(db_session):
        db_session.execute(text(f'CREATE TABLE "{pg_name}" (id INTEGER)'))
    db_session.commit()
    dt = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="Orig",
        pg_table_name=pg_name,
        columns=[{"name": "id", "type": "INTEGER"}],
        row_count=0,
        source_filename="orig.csv",
        status="active",
    )
    db_session.add(dt)
    db_session.commit()
    db_session.refresh(dt)
    return dt


class TestTableRestoreEndpoint:
    def test_admin_can_restore(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_datatable(db_session, project, suffix="admrest")
        v1 = admin_client.post(f"/api/tables/{dt.id}/versions").json()

        dt.display_name = "Renamed"
        db_session.add(dt)
        db_session.commit()

        res = admin_client.post(f"/api/tables/{dt.id}/versions/{v1['id']}/restore")
        assert res.status_code == 200, res.text
        assert res.json()["display_name"] == "Orig"

    def test_emits_domain_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_datatable(db_session, project, suffix="evt")
        v1 = admin_client.post(f"/api/tables/{dt.id}/versions").json()
        admin_client.post(f"/api/tables/{dt.id}/versions/{v1['id']}/restore")
        events = db_session.scalars(
            select(DomainEvent).where(col(DomainEvent.verb) == "asset.restored")
        ).all()
        assert any(e.payload.get("version_number") == v1["version_number"] for e in events)

    def test_cross_table_version_returns_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Defense-in-depth: a version of table A, passed as the
        # restore target for table B, must 404 before the
        # restore service runs.
        a = _seed_datatable(db_session, project, suffix="xa")
        b = _seed_datatable(db_session, project, suffix="xb")
        v_of_a = admin_client.post(f"/api/tables/{a.id}/versions").json()
        res = admin_client.post(f"/api/tables/{b.id}/versions/{v_of_a['id']}/restore")
        assert res.status_code == 404
    def test_non_admin_gets_403(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # user_client is authenticated but not an admin.
        dt = _seed_datatable(db_session, project, suffix="nonadm")
        # Non-admin can't even create a version because they
        # don't have project access — use the admin_client to
        # seed a snapshot first, then try the restore as user.
        import uuid as _uuid

        fake_version_id = _uuid.uuid4()
        res = user_client.post(f"/api/tables/{dt.id}/versions/{fake_version_id}/restore")
        # 403 before any DB work — admin gate fires first.
        assert res.status_code == 403


class TestDocumentRestoreEndpoint:
    def test_admin_can_restore(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = Document(
            id=uuid.uuid4(),
            title="Orig",
            source_path="/tmp/orig.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            chunk_count=0,
            processing_status="complete",
            kind="text",
        )
        db_session.add(doc)
        db_session.commit()
        v1 = admin_client.post(f"/api/documents/{doc.id}/versions").json()

        doc.title = "Renamed"
        db_session.add(doc)
        db_session.commit()

        res = admin_client.post(f"/api/documents/{doc.id}/versions/{v1['id']}/restore")
        assert res.status_code == 200
        assert res.json()["title"] == "Orig"


class TestDocumentWorkspaceRestoreEndpoint:
    def test_editor_can_restore_content_and_resets_realtime_state(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        workspace = admin_client.post(
            f"/api/projects/{project.id}/document-workspaces",
            json={
                "name": "Original draft",
                "description": "before",
                "materialized_text": "First draft.",
                "legacy_blocknote_json": {"blocks": [{"type": "paragraph"}]},
                "settings_json": {"mode": "review"},
            },
        ).json()
        v1 = admin_client.post(
            f"/api/document-workspaces/{workspace['id']}/versions?label=before"
        ).json()
        session_res = admin_client.post(
            "/api/realtime/sessions",
            json={
                "asset_kind": "document_workspace",
                "asset_id": workspace["id"],
                "doc_key": "body",
                "mode": "write",
            },
        )
        assert session_res.status_code == 200, session_res.text
        collab_id = session_res.json()["collab_document_id"]
        store = admin_client.post(
            f"/api/internal/realtime/documents/{collab_id}/store",
            json={
                "token": session_res.json()["token"],
                "ydoc_state_hex": "00ff",
                "materialized_text": "Realtime edited draft.",
                "materialized_json": {"blocks": [{"type": "paragraph"}, {"type": "note"}]},
            },
        )
        assert store.status_code == 200, store.text

        res = admin_client.post(
            f"/api/document-workspaces/{workspace['id']}/versions/{v1['id']}/restore"
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["name"] == "Original draft"
        assert body["description"] == "before"
        assert body["materialized_text"] == "First draft."
        assert body["legacy_blocknote_json"] == {"blocks": [{"type": "paragraph"}]}
        assert body["settings_json"] == {"mode": "review"}

        collab = db_session.get(CollabDocument, uuid.UUID(collab_id))
        assert collab is not None
        db_session.refresh(collab)
        assert collab.materialized_text == "First draft."
        assert collab.materialized_json == {"blocks": [{"type": "paragraph"}]}
        assert collab.ydoc_state is None

        workspace_row = db_session.get(DocumentWorkspace, uuid.UUID(workspace["id"]))
        assert workspace_row is not None
        db_session.refresh(workspace_row)
        versions = admin_client.get(f"/api/document-workspaces/{workspace['id']}/versions").json()
        assert versions[0]["label"] == f"restored_from_v{v1['version_number']}"
        assert versions[0]["version_number"] == v1["version_number"] + 1
        assert collab.last_checkpoint_version_id == uuid.UUID(versions[0]["id"])
        assert workspace_row.materialized_text == "First draft."

        events = db_session.scalars(
            select(DomainEvent).where(col(DomainEvent.verb) == "asset.restored")
        ).all()
        assert any(
            e.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value
            and e.asset_id == uuid.UUID(workspace["id"])
            and e.payload.get("version_number") == v1["version_number"]
            for e in events
        )

    def test_cross_workspace_version_returns_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        first = DocumentWorkspace(
            project_id=project.id,
            name="First workspace",
            materialized_text="First draft.",
        )
        second = DocumentWorkspace(
            project_id=project.id,
            name="Second workspace",
            materialized_text="Second draft.",
        )
        db_session.add(first)
        db_session.add(second)
        db_session.commit()
        db_session.refresh(first)
        db_session.refresh(second)
        first_version = admin_client.post(f"/api/document-workspaces/{first.id}/versions").json()

        res = admin_client.post(
            f"/api/document-workspaces/{second.id}/versions/{first_version['id']}/restore"
        )

        assert res.status_code == 404
