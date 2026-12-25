"""Integration tests for document consent endpoints + read-gate."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


@pytest.fixture
def document(db_session: Session, project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="consent-probe",
        source_path="/probe/consent-api",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestConsentCRUD:
    def test_post_records_consent(self, admin_client: TestClient, document: Document) -> None:
        res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={
                "subject_identifier": "P-001",
                "basis": "informed",
                "notes": "initial interview",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["subject_identifier"] == "P-001"
        assert body["basis"] == "informed"
        assert body["revoked_at"] is None

    def test_post_with_empty_basis_400(self, admin_client: TestClient, document: Document) -> None:
        res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "P-002", "basis": "   "},
        )
        assert res.status_code == 400, res.text

    def test_list_returns_newest_first(self, admin_client: TestClient, document: Document) -> None:
        admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "OLD", "basis": "informed"},
        )
        admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "NEW", "basis": "informed"},
        )
        res = admin_client.get(f"/api/documents/{document.id}/consents")
        assert res.status_code == 200, res.text
        rows = res.json()
        assert [r["subject_identifier"] for r in rows[:2]] == ["NEW", "OLD"]

    def test_revoke_flips_revoked_at(self, admin_client: TestClient, document: Document) -> None:
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "REV-1", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        res = admin_client.post(
            f"/api/documents/{document.id}/consents/{cid}/revoke",
            json={"reason": "participant emailed us"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["revoked_at"] is not None
        assert res.json()["revocation_reason"] == "participant emailed us"

    def test_revoke_on_bogus_consent_id_404(
        self, admin_client: TestClient, document: Document
    ) -> None:
        res = admin_client.post(
            f"/api/documents/{document.id}/consents/{uuid.uuid4()}/revoke",
            json={},
        )
        assert res.status_code == 404, res.text

    def test_revoke_mismatched_document_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        document: Document,
        project,
    ) -> None:
        """Defense against URL-ID swap: consent belongs to doc A,
        caller sends it under doc B. Same 404 shape as 'consent
        doesn't exist' so the endpoint isn't a presence oracle."""
        # Seed a consent on a SECOND document in the same project.
        other = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="other-doc",
            source_path="/probe/other",
        )
        db_session.add(other)
        db_session.commit()
        c_res = admin_client.post(
            f"/api/documents/{other.id}/consents",
            json={"subject_identifier": "X", "basis": "informed"},
        )
        other_cid = c_res.json()["id"]
        # Attempt to revoke via a URL that names the WRONG document.
        res = admin_client.post(
            f"/api/documents/{document.id}/consents/{other_cid}/revoke",
            json={"reason": "smuggle attempt"},
        )
        assert res.status_code == 404, res.text


class TestReadPathGate:
    def test_unrevoked_consents_dont_block_access(
        self, admin_client: TestClient, document: Document
    ) -> None:
        admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "A", "basis": "informed"},
        )
        res = admin_client.get(f"/api/documents/{document.id}")
        assert res.status_code == 200, res.text

    def test_revoked_consent_blocks_document_read_with_403(
        self, admin_client: TestClient, document: Document
    ) -> None:
        """The plan's central contract: one revoked consent row →
        document withdrawn from researcher access."""
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "W", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        admin_client.post(
            f"/api/documents/{document.id}/consents/{cid}/revoke",
            json={"reason": "withdrew"},
        )
        res = admin_client.get(f"/api/documents/{document.id}")
        assert res.status_code == 403, res.text
        assert "revoked" in res.text.lower()

    def test_revoked_consent_blocks_chunk_create_with_403(
        self, admin_client: TestClient, document: Document
    ) -> None:
        """Write-path regression guard: adding new chunks to a
        withdrawn document would be adding derived content from the
        withdrawn subject's data. Must 403."""
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "W-CREATE", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        admin_client.post(f"/api/documents/{document.id}/consents/{cid}/revoke", json={})
        res = admin_client.post(
            f"/api/documents/{document.id}/chunks",
            json={
                "document_id": str(document.id),
                "content": "derived content",
                "chunk_index": 0,
            },
        )
        assert res.status_code == 403, res.text

    def test_revoked_consent_blocks_chunks_read_with_403(
        self, admin_client: TestClient, document: Document
    ) -> None:
        """Without this, researchers could read raw text via the
        chunks endpoint even after revocation."""
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "Q", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        admin_client.post(
            f"/api/documents/{document.id}/consents/{cid}/revoke",
            json={},
        )
        res = admin_client.get(f"/api/documents/{document.id}/chunks")
        assert res.status_code == 403, res.text

    def test_revoked_consent_blocks_elements_read_with_403(
        self, admin_client: TestClient, document: Document
    ) -> None:
        """Structured elements carry the same raw research text as
        chunks, so revocation must gate the new content path too."""
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "E", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        admin_client.post(
            f"/api/documents/{document.id}/consents/{cid}/revoke",
            json={},
        )
        res = admin_client.get(f"/api/documents/{document.id}/elements")
        assert res.status_code == 403, res.text

    def test_list_endpoint_still_shows_withdrawn_document(
        self, admin_client: TestClient, document: Document
    ) -> None:
        """Consent listing is intentionally NOT gated — researchers +
        admins need to see the withdrawal state to act on it. This
        is the admin path for acknowledging + potentially
        reinstating a withdrawal."""
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "V", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        admin_client.post(
            f"/api/documents/{document.id}/consents/{cid}/revoke",
            json={},
        )
        res = admin_client.get(f"/api/documents/{document.id}/consents")
        assert res.status_code == 200, res.text
        rows = res.json()
        assert any(r["revoked_at"] is not None for r in rows)

    def test_regrant_reinstates_access(self, admin_client: TestClient, document: Document) -> None:
        """A re-grant (idempotent upsert) on a previously-revoked
        subject clears revoked_at, which flips the gate back off.
        Matches the "operator-signalled reinstatement" contract."""
        create_res = admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "R", "basis": "informed"},
        )
        cid = create_res.json()["id"]
        admin_client.post(
            f"/api/documents/{document.id}/consents/{cid}/revoke",
            json={},
        )
        # Re-grant (same subject_identifier) → clears revoked_at.
        admin_client.post(
            f"/api/documents/{document.id}/consents",
            json={"subject_identifier": "R", "basis": "informed"},
        )
        res = admin_client.get(f"/api/documents/{document.id}")
        assert res.status_code == 200, res.text


class TestAuthorization:
    def test_non_owner_gets_404_not_403(self, user_client: TestClient, document: Document) -> None:
        """Access check runs first and returns 404 — the consent
        gate (403) should NEVER fire for a caller who doesn't own
        the project. 403 would leak that the document exists."""
        res = user_client.get(f"/api/documents/{document.id}/consents")
        assert res.status_code == 404, res.text

    def test_unauthenticated_rejected(self, client: TestClient, document: Document) -> None:
        res = client.get(f"/api/documents/{document.id}/consents")
        assert res.status_code == 401, res.text
