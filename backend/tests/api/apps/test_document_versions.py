"""Integration tests for the document snapshot endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _seed_doc(
    db_session: Session, project: Project, *, title: str = "Doc", n_chunks: int = 2
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        title=title,
        source_path=f"/tmp/{title}.pdf",
        mime_type="application/pdf",
        tenant_id=project.tenant_id,
        project_id=project.id,
        content_hash="h",
        chunk_count=n_chunks,
        processing_status="complete",
        kind="text",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    for i in range(n_chunks):
        db_session.add(
            DocumentChunk(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                document_id=doc.id,
                chunk_index=i,
                content=f"chunk {i} body",
                token_count=3,
            )
        )
    db_session.commit()
    return doc


class TestDocumentVersionEndpoints:
    def test_manual_snapshot(
        self, admin_client: TestClient, project: Project, db_session: Session
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = admin_client.post(
            f"/api/documents/{doc.id}/versions",
            json={"label": "milestone"},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["version_number"] == 1
        assert body["label"] == "milestone"

    def test_list_newest_first(
        self, admin_client: TestClient, project: Project, db_session: Session
    ) -> None:
        doc = _seed_doc(db_session, project)
        admin_client.post(f"/api/documents/{doc.id}/versions", json={"label": "a"})
        admin_client.post(f"/api/documents/{doc.id}/versions", json={"label": "b"})
        rows = admin_client.get(f"/api/documents/{doc.id}/versions").json()
        assert [r["label"] for r in rows] == ["b", "a"]

    def test_read_full_snapshot(
        self, admin_client: TestClient, project: Project, db_session: Session
    ) -> None:
        doc = _seed_doc(db_session, project, n_chunks=3)
        created = admin_client.post(f"/api/documents/{doc.id}/versions").json()
        got = admin_client.get(f"/api/documents/{doc.id}/versions/{created['id']}").json()
        assert got["snapshot"]["chunk_count"] == 3
        assert len(got["snapshot"]["chunk_sample"]) == 3

    def test_count_endpoint(
        self, admin_client: TestClient, project: Project, db_session: Session
    ) -> None:
        doc = _seed_doc(db_session, project)
        admin_client.post(f"/api/documents/{doc.id}/versions")
        admin_client.post(f"/api/documents/{doc.id}/versions")
        count = admin_client.get(f"/api/documents/{doc.id}/versions/count").json()
        assert count == {"count": 2}

    def test_404_on_missing_doc(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/documents/{uuid.uuid4()}/versions")
        assert res.status_code == 404

    def test_cross_doc_url_swap_is_404(
        self, admin_client: TestClient, project: Project, db_session: Session
    ) -> None:
        d1 = _seed_doc(db_session, project, title="One")
        d2 = _seed_doc(db_session, project, title="Two")
        v1 = admin_client.post(f"/api/documents/{d1.id}/versions").json()
        res = admin_client.get(f"/api/documents/{d2.id}/versions/{v1['id']}")
        assert res.status_code == 404

    def test_label_too_long_rejected(
        self, admin_client: TestClient, project: Project, db_session: Session
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = admin_client.post(
            f"/api/documents/{doc.id}/versions",
            json={"label": "x" * 257},
        )
        assert res.status_code == 422
