"""Tests for the term usage endpoint + hydration helper."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.glossary import attach_term, create_term
from backend.modules.glossary.usage import assets_for_term_hydrated

pytestmark = pytest.mark.integration


def _doc(session: Session, project: Project, title: str) -> Document:
    d = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/x/{title}",
        chunk_count=0,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


class TestTermUsageEndpoint:
    def test_missing_term_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/glossary/{uuid.uuid4()}/usage")
        assert res.status_code == 404

    def test_term_with_no_assignments(self, admin_client: TestClient, db_session: Session) -> None:
        t = create_term(db_session, term="Unused")
        db_session.commit()
        body = admin_client.get(f"/api/glossary/{t.id}/usage").json()
        assert body["term"]["term"] == "Unused"
        assert body["assets"] == []

    def test_term_from_another_tenant_is_404(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        term = create_term(db_session, term="Tenant scoped", tenant_id=project.tenant_id)
        db_session.commit()

        response = admin_client.get(f"/api/glossary/{term.id}/usage")

        assert response.status_code == 404

    def test_hydrates_asset_and_project_name(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = create_term(db_session, term="Widespread", tenant_id=project.tenant_id)
        d = _doc(db_session, project, "uses-widespread")
        db_session.commit()
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=d.id,
            term_id=t.id,
        )
        db_session.commit()

        response = admin_client.get(
            f"/api/glossary/{t.id}/usage",
            headers={"X-Tenant-Id": str(project.tenant_id)},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["assets"]) == 1
        row = body["assets"][0]
        assert row["asset_kind"] == "document"
        assert row["asset_id"] == str(d.id)
        assert row["name"] == "uses-widespread"
        assert row["project_id"] == str(project.id)
        assert row["project_name"] == project.name

    def test_dangling_assignment_surfaces_with_null_name(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Attachments pointing at a hard-deleted asset still list in
        usage so admins can clean them up — name comes back null."""
        t = create_term(db_session, term="Ghost", tenant_id=project.tenant_id)
        d = _doc(db_session, project, "ephemeral")
        db_session.commit()
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=d.id,
            term_id=t.id,
        )
        db_session.commit()
        # Hard-delete the document without going through detach.
        db_session.delete(d)
        db_session.commit()

        response = admin_client.get(
            f"/api/glossary/{t.id}/usage",
            headers={"X-Tenant-Id": str(project.tenant_id)},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["assets"]) == 1
        assert body["assets"][0]["name"] is None


class TestAssetsForTermHydrated:
    def test_sort_order_stable(self, db_session: Session, project: Project) -> None:
        t = create_term(db_session, term="Order", tenant_id=project.tenant_id)
        d_b = _doc(db_session, project, "bravo")
        d_a = _doc(db_session, project, "alpha")
        db_session.commit()
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=d_b.id,
            term_id=t.id,
        )
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=d_a.id,
            term_id=t.id,
        )
        db_session.commit()

        rows = assets_for_term_hydrated(db_session, t.id, tenant_id=project.tenant_id)
        names = [r["name"] for r in rows]
        assert names == ["alpha", "bravo"]
