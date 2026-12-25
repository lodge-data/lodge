"""Tests for the admin storage footprint endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableStats

pytestmark = pytest.mark.integration


def _project(session: Session, owner: User, name: str) -> Project:
    p = Project(id=uuid.uuid4(), name=name, description="x", owner_id=owner.id)
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def _doc(session: Session, project: Project, title: str, chunks: int) -> Document:
    d = Document(
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=chunks,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


def _table(session: Session, project: Project, name: str, rows: int) -> DataTable:
    t = DataTable(
        project_id=project.id,
        display_name=name,
        pg_table_name=f"t_{name}_{uuid.uuid4().hex[:6]}",
        columns=[],
        row_count=rows,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _table_stats(session: Session, table: DataTable, bytes_: int) -> DataTableStats:
    stats = DataTableStats(
        datatable_id=table.id,
        record_count=table.row_count,
        next_row_id=table.row_count,
        total_size_bytes=bytes_,
        active_file_count=1,
    )
    session.add(stats)
    session.commit()
    session.refresh(stats)
    return stats


def _workspace(
    session: Session,
    project: Project,
    owner: User,
    name: str,
    bytes_: int,
) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        project_id=project.id,
        name=name,
        materialized_text="workspace body",
        blob_key=f"workspaces/{project.id}/{uuid.uuid4()}.docx",
        blob_etag=uuid.uuid4().hex,
        format="docx",
        size_bytes=bytes_,
        created_by=owner.id,
    )
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def _workspace_attachment(
    session: Session,
    workspace: DocumentWorkspace,
    project: Project,
    owner: User,
    bytes_: int,
) -> DocumentWorkspaceAttachment:
    attachment = DocumentWorkspaceAttachment(
        workspace_id=workspace.id,
        project_id=project.id,
        blob_key=f"attachments/{project.id}/{uuid.uuid4()}.bin",
        filename="evidence.bin",
        content_type="application/octet-stream",
        size_bytes=bytes_,
        uploaded_by=owner.id,
    )
    session.add(attachment)
    session.commit()
    session.refresh(attachment)
    return attachment


class TestAdminStorage:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/storage-footprint")
        assert res.status_code == 403

    def test_sums_per_project(
        self, admin_client: TestClient, admin_user: User, db_session: Session
    ) -> None:
        p = _project(db_session, admin_user, "Storage-A")
        _doc(db_session, p, "d1", 10)
        _doc(db_session, p, "d2", 20)
        t1 = _table(db_session, p, "t1", 100)
        t2 = _table(db_session, p, "t2", 200)
        _table_stats(db_session, t1, 1_024)
        _table_stats(db_session, t2, 2_048)
        workspace = _workspace(db_session, p, admin_user, "Draft", 4_096)
        _workspace_attachment(db_session, workspace, p, admin_user, 8_192)

        res = admin_client.get("/api/admin/storage-footprint")
        assert res.status_code == 200
        row = next(r for r in res.json()["rows"] if r["project_id"] == str(p.id))
        assert row["document_count"] == 2
        assert row["document_chunks"] == 30
        assert row["datatable_count"] == 2
        assert row["datatable_rows"] == 300
        assert row["datatable_bytes"] == 3_072
        assert row["document_workspace_bytes"] == 4_096
        assert row["document_attachment_bytes"] == 8_192
        assert row["known_bytes"] == 15_360
        assert isinstance(res.json()["object_storage_backend"], str)
        assert isinstance(res.json()["object_storage_encryption_configured"], bool)

    def test_project_with_only_docs_appears(
        self, admin_client: TestClient, admin_user: User, db_session: Session
    ) -> None:
        p = _project(db_session, admin_user, "Docs-Only")
        _doc(db_session, p, "lonely", 5)

        res = admin_client.get("/api/admin/storage-footprint")
        row = next(r for r in res.json()["rows"] if r["project_id"] == str(p.id))
        assert row["document_count"] == 1
        assert row["document_chunks"] == 5
        assert row["datatable_count"] == 0
        assert row["datatable_rows"] == 0
        assert row["known_bytes"] == 0

    def test_sorted_by_exact_bytes_before_logical_counts(
        self, admin_client: TestClient, admin_user: User, db_session: Session
    ) -> None:
        heavy = _project(db_session, admin_user, "heavy-storage")
        exact = _project(db_session, admin_user, "exact-byte-storage")
        _doc(db_session, heavy, "h", 50_000)
        table = _table(db_session, exact, "exact", 1)
        _table_stats(db_session, table, 1_000_000)

        res = admin_client.get("/api/admin/storage-footprint")
        order = [r["project_id"] for r in res.json()["rows"]]
        assert order.index(str(exact.id)) < order.index(str(heavy.id))

    def test_project_with_only_tracked_bytes_appears(
        self, admin_client: TestClient, admin_user: User, db_session: Session
    ) -> None:
        p = _project(db_session, admin_user, "Workspace-Only")
        _workspace(db_session, p, admin_user, "Bytes only", 9_999)

        res = admin_client.get("/api/admin/storage-footprint")
        row = next(r for r in res.json()["rows"] if r["project_id"] == str(p.id))
        assert row["document_count"] == 0
        assert row["datatable_count"] == 0
        assert row["known_bytes"] == 9_999

    def test_project_with_no_content_not_listed(
        self, admin_client: TestClient, admin_user: User, db_session: Session
    ) -> None:
        """A project that exists but has neither docs nor tables
        shouldn't clutter the report — storage footprint is an
        "active storage" view, not a project inventory."""
        empty = _project(db_session, admin_user, "nothing-here")

        res = admin_client.get("/api/admin/storage-footprint")
        ids = {r["project_id"] for r in res.json()["rows"]}
        assert str(empty.id) not in ids
