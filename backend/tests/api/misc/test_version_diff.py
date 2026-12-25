"""Integration tests for the version-diff endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import build_data_table_name
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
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


class TestTableDiff:
    def test_diff_two_versions(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_datatable(db_session, project, suffix="diffa")
        v1 = admin_client.post(f"/api/tables/{dt.id}/versions").json()
        # Mutate the datatable so v2 differs from v1.
        dt.display_name = "Renamed"
        dt.columns = [
            {"name": "id", "type": "INTEGER"},
            {"name": "email", "type": "TEXT"},
        ]
        db_session.add(dt)
        db_session.commit()
        v2 = admin_client.post(f"/api/tables/{dt.id}/versions").json()

        res = admin_client.get(f"/api/tables/{dt.id}/versions/{v1['id']}/diff/{v2['id']}")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["before"]["version_number"] == v1["version_number"]
        assert body["after"]["version_number"] == v2["version_number"]
        assert v2["version_number"] > v1["version_number"]

        scalars = {c["path"]: (c["before"], c["after"]) for c in body["diff"]["scalar_changes"]}
        assert scalars["display_name"] == ("Orig", "Renamed")

        # columns picks up an "added" entry for email.
        col_diffs = [d for d in body["diff"]["named_list_diffs"] if d["path"] == "columns"]
        assert len(col_diffs) == 1
        assert {a["name"] for a in col_diffs[0]["added"]} == {"email"}

    def test_identical_versions_show_unchanged_count(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_datatable(db_session, project, suffix="diffsame")
        v1 = admin_client.post(f"/api/tables/{dt.id}/versions").json()
        v2 = admin_client.post(f"/api/tables/{dt.id}/versions").json()
        res = admin_client.get(f"/api/tables/{dt.id}/versions/{v1['id']}/diff/{v2['id']}").json()
        # No meaningful changes between two back-to-back snapshots.
        assert res["diff"]["scalar_changes"] == []
        assert res["diff"]["named_list_diffs"] == []
        assert res["diff"]["unchanged"] > 0

    def test_cross_table_version_is_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        a = _seed_datatable(db_session, project, suffix="diffxa")
        b = _seed_datatable(db_session, project, suffix="diffxb")
        v_a = admin_client.post(f"/api/tables/{a.id}/versions").json()
        v_b = admin_client.post(f"/api/tables/{b.id}/versions").json()
        # Versions of table A passed to table B's URL — both
        # belong to different assets, so the endpoint must 404.
        res = admin_client.get(f"/api/tables/{b.id}/versions/{v_a['id']}/diff/{v_b['id']}")
        assert res.status_code == 404

    def test_missing_version_is_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        dt = _seed_datatable(db_session, project, suffix="diffmiss")
        v1 = admin_client.post(f"/api/tables/{dt.id}/versions").json()
        res = admin_client.get(f"/api/tables/{dt.id}/versions/{v1['id']}/diff/{uuid.uuid4()}")
        assert res.status_code == 404


class TestDocumentDiff:
    def test_diff_two_versions(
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
        v2 = admin_client.post(f"/api/documents/{doc.id}/versions").json()
        res = admin_client.get(
            f"/api/documents/{doc.id}/versions/{v1['id']}/diff/{v2['id']}"
        ).json()
        scalars = {c["path"]: (c["before"], c["after"]) for c in res["diff"]["scalar_changes"]}
        assert scalars["title"] == ("Orig", "Renamed")


class TestDocumentWorkspaceDiff:
    def test_diff_two_versions(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        workspace = admin_client.post(
            f"/api/projects/{project.id}/document-workspaces",
            json={
                "name": "Analysis draft",
                "materialized_text": "First workspace draft.",
                "legacy_blocknote_json": {"blocks": [{"type": "paragraph"}]},
            },
        ).json()
        v1 = admin_client.post(
            f"/api/document-workspaces/{workspace['id']}/versions?label=v1"
        ).json()
        update = admin_client.patch(
            f"/api/document-workspaces/{workspace['id']}",
            json={
                "materialized_text": "Second workspace draft.",
            },
        )
        assert update.status_code == 200, update.text
        v2 = admin_client.post(
            f"/api/document-workspaces/{workspace['id']}/versions?label=v2"
        ).json()

        res = admin_client.get(
            f"/api/document-workspaces/{workspace['id']}/versions/{v1['id']}/diff/{v2['id']}"
        )

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["before"]["version_number"] == v1["version_number"]
        assert body["after"]["version_number"] == v2["version_number"]
        assert v2["version_number"] > v1["version_number"]
        scalars = {c["path"]: (c["before"], c["after"]) for c in body["diff"]["scalar_changes"]}
        assert scalars["materialized_text"] == (
            "First workspace draft.",
            "Second workspace draft.",
        )
        lists = {
            c["path"]: (c["before_length"], c["after_length"])
            for c in body["diff"]["opaque_list_changes"]
        }
        # PATCH no longer accepts ``legacy_blocknote_json`` (legacy
        # field is read-only post-cutover), so this diff sees only the
        # ``materialized_text`` change.
        assert "legacy_blocknote_json.blocks" not in lists
        assert "materialized_json.blocks" not in lists

    def test_cross_workspace_version_is_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        first = DocumentWorkspace(
            project_id=project.id,
            name="First analysis draft",
            materialized_text="First draft.",
        )
        second = DocumentWorkspace(
            project_id=project.id,
            name="Second analysis draft",
            materialized_text="Second draft.",
        )
        db_session.add(first)
        db_session.add(second)
        db_session.commit()
        db_session.refresh(first)
        db_session.refresh(second)
        v1 = admin_client.post(f"/api/document-workspaces/{first.id}/versions").json()
        v2 = admin_client.post(f"/api/document-workspaces/{second.id}/versions").json()

        res = admin_client.get(
            f"/api/document-workspaces/{first.id}/versions/{v1['id']}/diff/{v2['id']}"
        )

        assert res.status_code == 404
