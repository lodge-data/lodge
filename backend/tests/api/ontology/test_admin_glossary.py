"""Tests for the admin glossary CRUD endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.glossary import TERM_STATUSES, attach_term

pytestmark = pytest.mark.integration


class TestAdminGlossaryCRUD:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        assert user_client.get("/api/admin/glossary").status_code == 403

    def test_list_exposes_statuses(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/glossary")
        assert res.status_code == 200
        body = res.json()
        assert set(body["statuses"]) == set(TERM_STATUSES)

    def test_create_and_list(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/glossary",
            json={"term": "Revenue", "definition": "gross sales"},
        )
        assert res.status_code == 201
        term_id = res.json()["id"]

        listing = admin_client.get("/api/admin/glossary").json()
        names = [t["term"] for t in listing["terms"]]
        assert "Revenue" in names
        assert any(t["id"] == term_id for t in listing["terms"])

    def test_list_includes_usage_count_and_project_name(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        created = admin_client.post(
            "/api/admin/glossary",
            json={"term": "Project KPI", "project_id": str(project.id)},
        ).json()
        doc = Document(
            project_id=project.id,
            title="uses-project-kpi",
            source_path="/x",
            chunk_count=0,
        )
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            term_id=uuid.UUID(created["id"]),
        )
        db_session.commit()

        listing = admin_client.get(
            f"/api/admin/glossary?project_id={project.id}&include_tenant_wide=false"
        ).json()
        row = next(t for t in listing["terms"] if t["id"] == created["id"])
        assert row["usage_count"] == 1
        assert row["project_name"] == project.name

    def test_create_with_parent(self, admin_client: TestClient) -> None:
        parent = admin_client.post("/api/admin/glossary", json={"term": "Customer"}).json()
        child = admin_client.post(
            "/api/admin/glossary",
            json={"term": "Active", "parent_id": parent["id"]},
        ).json()
        assert child["parent_id"] == parent["id"]

    def test_unknown_status_is_400(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/glossary",
            json={"term": "Bad", "status": "nonsense"},
        )
        assert res.status_code == 400

    def test_patch_fields(self, admin_client: TestClient) -> None:
        created = admin_client.post(
            "/api/admin/glossary",
            json={"term": "Patchable", "definition": "old"},
        ).json()
        res = admin_client.patch(
            f"/api/admin/glossary/{created['id']}",
            json={"definition": "new", "status": "deprecated"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["definition"] == "new"
        assert body["status"] == "deprecated"

    def test_patch_unset_parent(self, admin_client: TestClient) -> None:
        parent = admin_client.post("/api/admin/glossary", json={"term": "Parent"}).json()
        child = admin_client.post(
            "/api/admin/glossary",
            json={"term": "Child", "parent_id": parent["id"]},
        ).json()
        promoted = admin_client.patch(
            f"/api/admin/glossary/{child['id']}",
            json={"unset_parent": True},
        ).json()
        assert promoted["parent_id"] is None

    def test_patch_missing_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            f"/api/admin/glossary/{uuid.uuid4()}",
            json={"status": "approved"},
        )
        assert res.status_code == 404

    def test_delete(self, admin_client: TestClient, db_session: Session) -> None:
        created = admin_client.post("/api/admin/glossary", json={"term": "Deletable"}).json()
        res = admin_client.delete(f"/api/admin/glossary/{created['id']}")
        assert res.status_code == 204
        assert db_session.get(GlossaryTerm, uuid.UUID(created["id"])) is None

    def test_delete_missing_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.delete(f"/api/admin/glossary/{uuid.uuid4()}")
        assert res.status_code == 404
