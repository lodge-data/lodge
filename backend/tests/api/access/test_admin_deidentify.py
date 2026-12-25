"""Integration tests for /api/admin/documents/{id}/deidentify."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select as sa_select
from sqlmodel import Session

from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document, DocumentChunk

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _seed_doc_with_phi_chunks(db_session: Session, project, *, chunks: list[str]) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="patient-intake-raw",
        source_path="/probe/phi",
    )
    db_session.add(doc)
    db_session.flush()
    for i, content in enumerate(chunks):
        db_session.add(
            DocumentChunk(
                id=uuid.uuid4(),
                document_id=doc.id,
                chunk_index=i,
                content=content,
                token_count=len(content.split()),
            )
        )
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestDeidentifyEndpoint:
    def test_creates_derivative_document_with_masked_chunks(
        self, admin_client: TestClient, db_session: Session, project
    ) -> None:
        tenant_id = uuid.uuid4()
        project.tenant_id = tenant_id
        db_session.add(project)
        db_session.commit()
        source = _seed_doc_with_phi_chunks(
            db_session,
            project,
            chunks=[
                "Patient SSN 123-45-6789 admitted 2024-03-15.",
                "Contact jane@hospital.example.org or 415-555-0100.",
            ],
        )
        res = admin_client.post(f"/api/admin/documents/{source.id}/deidentify")
        assert res.status_code == 201, res.text
        body = res.json()
        new_id = uuid.UUID(body["deidentified_document_id"])
        assert new_id != source.id
        assert body["source_document_id"] == str(source.id)
        assert body["chunk_count"] == 2
        assert body["total_redactions"] >= 4  # SSN + DATE + EMAIL + PHONE

        # Source is untouched.
        db_session.refresh(source)
        source_chunks = (
            db_session.execute(
                sa_select(DocumentChunk)
                .where(DocumentChunk.document_id == source.id)
                .order_by(DocumentChunk.chunk_index)  # type: ignore[arg-type]
            )
            .scalars()
            .all()
        )
        assert "123-45-6789" in source_chunks[0].content
        assert "jane@hospital.example.org" in source_chunks[1].content

        # Derivative has masked content.
        new_chunks = (
            db_session.execute(
                sa_select(DocumentChunk)
                .where(DocumentChunk.document_id == new_id)
                .order_by(DocumentChunk.chunk_index)  # type: ignore[arg-type]
            )
            .scalars()
            .all()
        )
        assert len(new_chunks) == 2
        all_content = "\n".join(c.content for c in new_chunks)
        assert "123-45-6789" not in all_content
        assert "jane@hospital.example.org" not in all_content
        assert "415-555-0100" not in all_content
        assert "[REDACTED:SSN]" in all_content
        assert "[REDACTED:EMAIL]" in all_content

        # Title carries the deidentified marker.
        new_doc = db_session.get(Document, new_id)
        assert new_doc is not None
        assert new_doc.tenant_id == tenant_id
        assert new_doc.title.startswith("[deidentified] ")
        assert "patient-intake-raw" in new_doc.title
        assert {chunk.tenant_id for chunk in new_chunks} == {tenant_id}

    def test_derivative_carries_source_document_fk(
        self, admin_client: TestClient, db_session: Session, project
    ) -> None:
        """Lineage must be queryable via SQL — a FK column on the
        derivative pointing back to its source, not just a
        JSON-embedded id in the audit_log. Regression guard: if
        the FK isn't populated, ``SELECT * FROM documents WHERE
        source_document_id = X`` returns empty and IRB can't
        reconstruct the chain-of-custody from SQL."""
        source = _seed_doc_with_phi_chunks(db_session, project, chunks=["SSN 111-22-3333"])
        res = admin_client.post(f"/api/admin/documents/{source.id}/deidentify")
        assert res.status_code == 201, res.text
        new_id = uuid.UUID(res.json()["deidentified_document_id"])
        new_doc = db_session.get(Document, new_id)
        assert new_doc is not None
        assert new_doc.source_document_id == source.id

    def test_emits_audit_event_with_category_counts(
        self, admin_client: TestClient, db_session: Session, project
    ) -> None:
        """Regression guard: if someone silently removes the
        record_event call, the institutional IRB record of the
        transformation vanishes. Auditors need the per-category
        counts so they can characterize what class of PHI was
        in the raw document."""
        source = _seed_doc_with_phi_chunks(
            db_session,
            project,
            chunks=["SSN 111-22-3333 and email x@y.com on 2024-01-01."],
        )
        admin_client.post(f"/api/admin/documents/{source.id}/deidentify")
        events = (
            db_session.execute(
                sa_select(AuditLog).where(
                    AuditLog.event_type == "hipaa.deidentify",
                )
            )
            .scalars()
            .all()
        )
        # At least one matching our source.
        matching = [
            e for e in events if e.details and e.details.get("source_document_id") == str(source.id)
        ]
        assert len(matching) == 1
        evt = matching[0]
        assert evt.details is not None
        assert evt.details.get("chunk_count") == 1
        assert evt.details.get("total_redactions") >= 3
        cats = evt.details.get("redactions_by_category") or {}
        assert cats.get("SSN") == 1
        assert cats.get("EMAIL") == 1
        assert cats.get("DATE") == 1

    def test_empty_document_produces_empty_derivative(
        self, admin_client: TestClient, db_session: Session, project
    ) -> None:
        """A document with zero chunks should still produce a valid
        derivative (chunk_count=0), so the operator has a
        "nothing to redact, reviewed" artifact. Regression guard
        against an early-return that'd make the endpoint refuse
        to materialize the derivative."""
        source = _seed_doc_with_phi_chunks(db_session, project, chunks=[])
        res = admin_client.post(f"/api/admin/documents/{source.id}/deidentify")
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["chunk_count"] == 0
        assert body["total_redactions"] == 0

    def test_missing_document_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/admin/documents/{uuid.uuid4()}/deidentify")
        assert res.status_code == 404, res.text

    def test_orphan_document_400(self, admin_client: TestClient, db_session: Session) -> None:
        """Documents without a project can't be de-identified —
        there's nowhere to attach the derivative. Reject with 400
        not 404 so the caller knows the doc exists but can't be
        processed."""
        doc = Document(
            id=uuid.uuid4(),
            project_id=None,
            title="orphan",
            source_path="/probe/orphan",
        )
        db_session.add(doc)
        db_session.commit()
        res = admin_client.post(f"/api/admin/documents/{doc.id}/deidentify")
        assert res.status_code == 400, res.text


class TestAuthorization:
    def test_non_admin_rejected(
        self, user_client: TestClient, db_session: Session, project
    ) -> None:
        doc = _seed_doc_with_phi_chunks(db_session, project, chunks=["safe content"])
        res = user_client.post(f"/api/admin/documents/{doc.id}/deidentify")
        assert res.status_code in (401, 403)

    def test_unauthenticated_rejected(
        self, client: TestClient, db_session: Session, project
    ) -> None:
        doc = _seed_doc_with_phi_chunks(db_session, project, chunks=["safe content"])
        res = client.post(f"/api/admin/documents/{doc.id}/deidentify")
        assert res.status_code == 401, res.text


class TestDeidentifyEmitsLineageEdge:
    def test_creates_deidentified_from_edge(
        self, admin_client: TestClient, db_session: Session, project
    ) -> None:
        """Pin: every de-identification adds an asset_edges row
        (DOCUMENT, source_id) → (DOCUMENT, new_id) with edge_type
        ``deidentified_from``. Without it, the lineage API loses
        the parent linkage that the SQL ``source_document_id`` FK
        records — researchers tracing back from a downstream use
        of the de-identified copy would not see the original
        PHI-bearing document in the lineage graph."""
        from backend.models.assets.edges import AssetEdge

        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.flush()
        source = _seed_doc_with_phi_chunks(
            db_session,
            project,
            chunks=["Patient SSN 123-45-6789 admitted 2024-03-15."],
        )
        res = admin_client.post(f"/api/admin/documents/{source.id}/deidentify")
        assert res.status_code == 201, res.text
        new_id = uuid.UUID(res.json()["deidentified_document_id"])

        edges = list(
            db_session.scalars(
                sa_select(AssetEdge).where(
                    AssetEdge.upstream_kind == "document",
                    AssetEdge.upstream_id == source.id,
                    AssetEdge.downstream_kind == "document",
                    AssetEdge.downstream_id == new_id,
                    AssetEdge.edge_type == "deidentified_from",
                )
            )
        )
        assert len(edges) == 1, "expected exactly one deidentified_from edge"
        assert edges[0].tenant_id == project.tenant_id
        # Edge metadata carries the redaction roll-up so a lineage-
        # graph reader can show "lost 5 SSNs + 3 phone numbers"
        # without joining the audit log.
        meta = edges[0].edge_metadata or {}
        assert meta.get("total_redactions", 0) >= 1
        assert isinstance(meta.get("redactions_by_category"), dict)
