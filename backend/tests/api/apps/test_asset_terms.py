"""Tests for per-asset glossary term endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.glossary import attach_term, create_term

pytestmark = pytest.mark.integration


def _doc(session: Session, project: Project) -> Document:
    d = Document(
        project_id=project.id,
        title=f"d-{uuid.uuid4()}",
        source_path="/x",
        chunk_count=0,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


class TestAssetTermsGet:
    def test_empty_asset(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = admin_client.get(f"/api/assets/document/{doc.id}/terms")
        assert res.status_code == 200
        body = res.json()
        assert body["assigned"] == []

    def test_assigned_and_available(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        tenant_term = create_term(db_session, term="Tenant", tenant_id=project.tenant_id)
        create_term(db_session, term="Project", project_id=project.id)
        db_session.commit()
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            term_id=tenant_term.id,
        )
        db_session.commit()

        body = admin_client.get(f"/api/assets/document/{doc.id}/terms").json()
        assigned_names = [t["term"] for t in body["assigned"]]
        assert assigned_names == ["Tenant"]
        available_names = {t["term"] for t in body["available"]}
        assert available_names == {"Tenant", "Project"}

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/terms")
        assert res.status_code == 404


class TestAttachDetach:
    def test_attach_and_detach(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        term = create_term(db_session, term="Cycle", tenant_id=project.tenant_id)
        db_session.commit()

        attached = admin_client.post(
            f"/api/assets/document/{doc.id}/terms",
            json={"term_id": str(term.id)},
        )
        assert attached.status_code == 200
        names = [t["term"] for t in attached.json()["assigned"]]
        assert names == ["Cycle"]

        detached = admin_client.delete(f"/api/assets/document/{doc.id}/terms/{term.id}")
        assert detached.status_code == 204

        post = admin_client.get(f"/api/assets/document/{doc.id}/terms").json()
        assert post["assigned"] == []

    def test_attach_idempotent(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        term = create_term(db_session, term="Dedup", tenant_id=project.tenant_id)
        db_session.commit()

        for _ in range(3):
            admin_client.post(
                f"/api/assets/document/{doc.id}/terms",
                json={"term_id": str(term.id)},
            )

        body = admin_client.get(f"/api/assets/document/{doc.id}/terms").json()
        assert len(body["assigned"]) == 1

    def test_detach_missing_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        res = admin_client.delete(f"/api/assets/document/{doc.id}/terms/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_attach_non_owner_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _doc(db_session, project)
        term = create_term(db_session, term="Guarded", tenant_id=project.tenant_id)
        db_session.commit()
        res = user_client.post(
            f"/api/assets/document/{doc.id}/terms",
            json={"term_id": str(term.id)},
        )
        assert res.status_code == 404
