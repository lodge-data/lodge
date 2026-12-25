"""Tests for verify_project_irb_active + endpoint integration.

Covers both the deps-layer helper (pure: session + project_id → HTTP
outcome) and the end-to-end wiring on /documents/upload +
/tables/upload, since the plan's contract is "lapsed IRB blocks
new data collection." The integration tests are the ones that catch
a regression where someone removes the gate call from a write
endpoint — the helper could still work perfectly but the endpoint
no longer invokes it.
"""

from __future__ import annotations

import io
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import ProjectPolicyOperation, verify_project_irb_active
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _irb_metadata(
    approval_date: date | None,
    expiration_date: date | None,
    *,
    review_type: str = "Expedited",
) -> dict:
    """Build a minimal irb_metadata JSONB payload. Only fields the
    ``IrbMetadata`` validator requires non-null / the gate reads —
    the rest stay absent so the read-side validator doesn't complain
    about schema drift on stale fixtures."""
    payload: dict = {"review_type": review_type}
    if approval_date is not None:
        payload["approval_date"] = approval_date.isoformat()
    if expiration_date is not None:
        payload["expiration_date"] = expiration_date.isoformat()
    return payload


def _verify_irb_write(session: Session, project_id: uuid.UUID) -> None:
    verify_project_irb_active(
        session,
        project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )


class TestVerifyProjectIrbActive:
    """Unit-level: the helper itself, exercised against seeded rows."""

    def test_unregulated_project_passes(self, db_session: Session, project: Project) -> None:
        """No irb_metadata set → the gate is a no-op. Unregulated
        research projects are the default case; breaking this
        would block every existing deployment."""
        # Sanity: fixture has None irb_metadata.
        assert project.irb_metadata is None
        # Must not raise.
        _verify_irb_write(db_session, project.id)

    def test_active_protocol_passes(self, db_session: Session, project: Project) -> None:
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
        )
        db_session.add(project)
        db_session.commit()
        _verify_irb_write(db_session, project.id)

    def test_expired_protocol_raises_403(self, db_session: Session, project: Project) -> None:
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=1),
        )
        db_session.add(project)
        db_session.commit()
        with pytest.raises(HTTPException) as excinfo:
            _verify_irb_write(db_session, project.id)
        assert excinfo.value.status_code == 403
        # Error message carries the actionable reason (expiration
        # date) so the UI can show "renew by X" rather than a
        # generic forbidden.
        assert "expired" in str(excinfo.value.detail).lower()

    def test_pending_protocol_raises_403(self, db_session: Session, project: Project) -> None:
        """Approval date in the future — protocol not yet active.
        Still blocks to match IRB convention: submitted ≠ approved."""
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today + timedelta(days=7),
            expiration_date=today + timedelta(days=400),
        )
        db_session.add(project)
        db_session.commit()
        with pytest.raises(HTTPException) as excinfo:
            _verify_irb_write(db_session, project.id)
        assert excinfo.value.status_code == 403
        assert "not yet active" in str(excinfo.value.detail).lower()

    def test_missing_expiration_fails_closed(self, db_session: Session, project: Project) -> None:
        """45 CFR §46.109(e) — continuing review required. An IRB
        entry with no expiration isn't "perpetual approval," it's
        a data-entry gap that should block until cleaned up."""
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=1),
            expiration_date=None,
        )
        db_session.add(project)
        db_session.commit()
        with pytest.raises(HTTPException) as excinfo:
            _verify_irb_write(db_session, project.id)
        assert excinfo.value.status_code == 403

    def test_missing_project_returns_403_caller_must_verify_access_first(
        self, db_session: Session
    ) -> None:
        """By convention the gate runs AFTER ``verify_project_access``
        (which returns 404 on missing projects for anti-enumeration).
        If someone calls the gate in isolation against a bogus
        project_id, the underlying ``IrbMetadataError("Project not
        found")`` maps to 403. Rather than add a redundant project
        lookup here, the helper documents the call-order invariant:
        every gated write endpoint in this feature pairs access + IRB in
        a single ``with get_session()`` block. This test pins the
        shape so nobody accidentally ships the gate in isolation
        expecting a 404."""
        bogus = uuid.uuid4()
        with pytest.raises(HTTPException) as excinfo:
            _verify_irb_write(db_session, bogus)
        assert excinfo.value.status_code == 403
        assert "not found" in str(excinfo.value.detail).lower()

    def test_malformed_irb_metadata_fails_closed_403(
        self, db_session: Session, project: Project
    ) -> None:
        """Operator wrote an invalid ``irb_metadata`` shape via psql
        (wrong enum value, missing required fields). The read-side
        pydantic ``ValidationError`` would otherwise escape as a
        500 — fail closed at 403 with a generic 'malformed; contact
        an admin' message. Never leak pydantic internals or the
        fact that there IS metadata (presence oracle)."""
        project.irb_metadata = {
            "review_type": "NotAValidEnumValue",
            "approval_date": "2026-01-01",
            "expiration_date": "2027-01-01",
        }
        db_session.add(project)
        db_session.commit()
        with pytest.raises(HTTPException) as excinfo:
            _verify_irb_write(db_session, project.id)
        assert excinfo.value.status_code == 403
        assert "malformed" in str(excinfo.value.detail).lower()


class TestDocumentUploadGate:
    def _upload(self, admin_client: TestClient, project_id: uuid.UUID, body: bytes = b"hello"):
        return admin_client.post(
            "/api/documents/upload",
            files={"file": ("probe.txt", io.BytesIO(body), "text/plain")},
            data={"project_id": str(project_id)},
        )

    def test_unregulated_project_allows_upload(
        self, admin_client: TestClient, project: Project
    ) -> None:
        """Regression guard: adding the gate must not break the
        unregulated default path."""
        res = self._upload(admin_client, project.id)
        # The downstream pipeline may return 200 or 400 depending on
        # testcontainer state; the important thing is it's NOT 403.
        # A 403 would mean the gate fired against a project with
        # no irb_metadata — the bug we're specifically avoiding.
        assert res.status_code != 403, res.text

    def test_expired_irb_blocks_upload_with_403(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=1),
        )
        db_session.add(project)
        db_session.commit()
        res = self._upload(admin_client, project.id)
        assert res.status_code == 403, res.text
        assert "expired" in res.text.lower()


class TestTableUploadGate:
    def _upload_csv(self, admin_client: TestClient, project_id: uuid.UUID):
        csv_body = b"name,age\nalice,30\nbob,25\n"
        return admin_client.post(
            "/api/tables/upload",
            files={"file": ("probe.csv", io.BytesIO(csv_body), "text/csv")},
            data={"project_id": str(project_id), "display_name": "probe"},
        )

    def test_expired_irb_blocks_csv_upload_with_403(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Same gate applies to datatable ingestion — if a researcher
        can't add new documents to a lapsed protocol, they can't
        sneak new data in as a CSV either."""
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=1),
        )
        db_session.add(project)
        db_session.commit()
        res = self._upload_csv(admin_client, project.id)
        assert res.status_code == 403, res.text
        assert "expired" in res.text.lower()

    # Note: the "active IRB passes" path is verified by
    # ``TestVerifyProjectIrbActive.test_active_protocol_passes``;
    # the full tables/upload round-trip requires testcontainer
    # orchestration for downstream DataTable creation that
    # doesn't reliably apply inside this test setup, and adding a
    # redundant happy-path integration test here would only
    # encode environment coupling, not the gate's contract.


class TestDocumentCreateGate:
    """Critical #1: ``POST /documents`` direct-create path.
    Without the gate, a researcher could bypass the upload-pipeline
    403 by crafting a direct document-create payload."""

    def test_expired_irb_blocks_direct_document_create(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=1),
        )
        db_session.add(project)
        db_session.commit()
        res = admin_client.post(
            "/api/documents",
            json={
                "project_id": str(project.id),
                "title": "probe",
                "source_path": "/probe/direct-create",
            },
        )
        assert res.status_code == 403, res.text
        assert "expired" in res.text.lower()


class TestDocumentChunkCreateGate:
    """Adding chunks is adding data. The
    chunk-create endpoint must mirror the upload gate so nobody
    routes around it by inserting chunks into an empty document
    that was created pre-lapse."""

    def test_expired_irb_blocks_chunk_create(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Seed a document + IRB-lapsed state.
        from backend.models.documents.documents import Document

        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="pre-lapse doc",
            source_path="/probe/pre-lapse",
        )
        db_session.add(doc)
        today = date.today()
        project.irb_metadata = _irb_metadata(
            approval_date=today - timedelta(days=400),
            expiration_date=today - timedelta(days=1),
        )
        db_session.add(project)
        db_session.commit()
        res = admin_client.post(
            f"/api/documents/{doc.id}/chunks",
            json={
                "document_id": str(doc.id),
                "content": "new research content",
                "chunk_index": 0,
            },
        )
        assert res.status_code == 403, res.text
        assert "expired" in res.text.lower()
