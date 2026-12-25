"""Tests for the document consent service."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.modules.compliance.consent import (
    ConsentRecordError,
    has_any_revoked_consent,
    list_consents,
    record_consent,
    revoke_consent,
    revoked_document_ids,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def document(db_session: Session, project) -> Document:
    """Reuses the shared ``project`` fixture (which also seeds an
    admin user) so FK constraints on documents + consent rows
    resolve without a per-test user/project seed."""
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="interview-1",
        source_path="/probe/consent",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestRecordConsent:
    def test_creates_row_with_defaults(self, db_session: Session, document: Document) -> None:
        row = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="P001",
        )
        db_session.commit()
        assert row.document_id == document.id
        assert row.subject_identifier == "P001"
        assert row.basis == "informed"
        assert row.granted_at is not None
        assert row.revoked_at is None

    def test_empty_basis_raises(self, db_session: Session, document: Document) -> None:
        with pytest.raises(ConsentRecordError):
            record_consent(
                db_session,
                document.id,
                basis="   ",
                subject_identifier="P002",
            )

    def test_regrant_updates_existing_row_and_clears_revocation(
        self, db_session: Session, document: Document
    ) -> None:
        """An admin re-granting consent for a previously-revoked
        subject is the deliberate 'reinstate' path. The row's
        revoked_at / revocation_reason must clear; the granted_at
        must advance to the new timestamp."""
        first = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="P003",
        )
        db_session.commit()
        revoke_consent(db_session, document.id, first.id, reason="initial withdrawal")
        db_session.commit()
        assert first.revoked_at is not None

        new_grant = datetime.now(timezone.utc) + timedelta(minutes=1)
        second = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="P003",
            granted_at=new_grant,
        )
        db_session.commit()
        assert second.id == first.id  # same row
        assert second.revoked_at is None
        assert second.revocation_reason is None
        # psycopg2 returns tz-naive datetimes by default on some
        # setups; compare unix timestamps for tz-tolerance.
        assert second.granted_at.replace(tzinfo=None) == new_grant.replace(tzinfo=None)

    def test_regrant_with_different_subject_creates_distinct_row(
        self, db_session: Session, document: Document
    ) -> None:
        """Each subject gets their own row — a regrant for P003 must
        not collide with an existing row for P004."""
        a = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="P004",
        )
        b = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="P005",
        )
        db_session.commit()
        assert a.id != b.id


class TestRevokeConsent:
    def test_revokes_with_timestamp_and_reason(
        self, db_session: Session, document: Document
    ) -> None:
        row = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="R001",
        )
        db_session.commit()
        revoked = revoke_consent(
            db_session,
            document.id,
            row.id,
            reason="subject requested removal",
        )
        db_session.commit()
        assert revoked.revoked_at is not None
        assert revoked.revocation_reason == "subject requested removal"

    def test_revoke_is_idempotent_preserves_original_timestamp(
        self, db_session: Session, document: Document
    ) -> None:
        """Audit integrity: the first revocation's wall-clock AND
        reason are the compliance-relevant pair. A second Revoke
        click with the same reason is a no-op; a replay of the
        existing row should return it unchanged."""
        row = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="R002",
        )
        db_session.commit()
        first = revoke_consent(db_session, document.id, row.id, reason="first")
        db_session.commit()
        first_stamp = first.revoked_at
        assert first_stamp is not None

        # Second revoke with NO reason + same reason replay: both
        # are no-ops (no error, no mutation).
        again_noreason = revoke_consent(db_session, document.id, row.id)
        assert again_noreason.revoked_at == first_stamp
        assert again_noreason.revocation_reason == "first"

        replay = revoke_consent(db_session, document.id, row.id, reason="first")
        assert replay.revoked_at == first_stamp
        assert replay.revocation_reason == "first"

    def test_revoke_rejects_conflicting_reason_override(
        self, db_session: Session, document: Document
    ) -> None:
        """Attempting to change the recorded reason via a second
        revoke call must raise — otherwise the stored reason
        decouples from revoked_at and an auditor can't trust the
        pair. If the caller genuinely needs to update the reason,
        they go through a dedicated admin path (which doesn't
        exist yet — out of scope here)."""
        row = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="R004",
        )
        db_session.commit()
        revoke_consent(db_session, document.id, row.id, reason="original")
        db_session.commit()
        with pytest.raises(ConsentRecordError):
            revoke_consent(db_session, document.id, row.id, reason="different-story")

    def test_mismatched_document_raises(self, db_session: Session, document: Document) -> None:
        """Defense against URL-ID swap: consent_id belongs to doc A,
        but URL says doc B. Reject as 'not found' with the same
        message as true-not-found so the endpoint isn't a
        consent-existence oracle."""
        row = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="R003",
        )
        db_session.commit()
        bogus_doc_id = uuid.uuid4()
        with pytest.raises(ConsentRecordError):
            revoke_consent(db_session, bogus_doc_id, row.id)

    def test_unknown_consent_id_raises(self, db_session: Session, document: Document) -> None:
        with pytest.raises(ConsentRecordError):
            revoke_consent(db_session, document.id, uuid.uuid4())


class TestHasAnyRevokedConsent:
    def test_no_consents_returns_false(self, db_session: Session, document: Document) -> None:
        """Ungated baseline — a document with no consent rows at all
        is NOT withdrawn. The gate only blocks on explicit
        revocation signals."""
        assert has_any_revoked_consent(db_session, document.id) is False

    def test_only_active_consents_returns_false(
        self, db_session: Session, document: Document
    ) -> None:
        record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="A1",
        )
        record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="A2",
        )
        db_session.commit()
        assert has_any_revoked_consent(db_session, document.id) is False

    def test_any_revoked_flips_gate(self, db_session: Session, document: Document) -> None:
        """A single subject withdrawing takes the whole document
        offline. Regression guard for the contract described in
        the plan."""
        row = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="W1",
        )
        # Seed active consents alongside; one withdrawal trumps any
        # number of actives.
        record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="A3",
        )
        db_session.commit()
        revoke_consent(db_session, document.id, row.id, reason="withdrew")
        db_session.commit()
        assert has_any_revoked_consent(db_session, document.id) is True


class TestListConsents:
    def test_returns_newest_granted_first(self, db_session: Session, document: Document) -> None:
        base = datetime.now(timezone.utc)
        record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="OLD",
            granted_at=base - timedelta(hours=2),
        )
        record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="NEW",
            granted_at=base,
        )
        db_session.commit()
        rows = list_consents(db_session, document.id)
        assert [r.subject_identifier for r in rows] == ["NEW", "OLD"]


class TestRevokedDocumentIds:
    """Batch helper used by the RAG/semantic-search filter."""

    def test_empty_input_returns_empty_no_query(self, db_session: Session) -> None:
        assert revoked_document_ids(db_session, []) == set()

    def test_returns_only_ids_with_revoked_consents(self, db_session: Session, project) -> None:
        """Docs split into 4 groups: no consent, only active, at
        least one revoked, nonexistent. Only the revoked-group id
        should come back."""
        docs: dict[str, Document] = {}
        for label in ("none", "active", "revoked", "mixed"):
            doc = Document(
                id=uuid.uuid4(),
                project_id=project.id,
                title=f"batch-{label}",
                source_path=f"/batch/{label}",
            )
            db_session.add(doc)
            docs[label] = doc
        db_session.commit()

        # active: one active consent, no revocation
        record_consent(
            db_session,
            docs["active"].id,
            basis="informed",
            subject_identifier="A",
        )
        # revoked: one consent that will be revoked
        rev_row = record_consent(
            db_session,
            docs["revoked"].id,
            basis="informed",
            subject_identifier="R",
        )
        # mixed: one active + one revoked
        record_consent(
            db_session,
            docs["mixed"].id,
            basis="informed",
            subject_identifier="M-ACTIVE",
        )
        mixed_rev_row = record_consent(
            db_session,
            docs["mixed"].id,
            basis="informed",
            subject_identifier="M-REVOKED",
        )
        db_session.commit()
        revoke_consent(db_session, docs["revoked"].id, rev_row.id)
        revoke_consent(db_session, docs["mixed"].id, mixed_rev_row.id)
        db_session.commit()

        nonexistent = uuid.uuid4()
        blocked = revoked_document_ids(
            db_session,
            [
                docs["none"].id,
                docs["active"].id,
                docs["revoked"].id,
                docs["mixed"].id,
                nonexistent,
            ],
        )
        assert blocked == {docs["revoked"].id, docs["mixed"].id}


class TestSubjectIdentifierConstraint:
    def test_null_subject_bulk_row_and_named_rows_coexist(
        self, db_session: Session, document: Document
    ) -> None:
        """``postgresql_nulls_not_distinct`` lets a single
        ``subject_identifier=NULL`` 'bulk consent' row coexist with
        any number of named rows. This is the case when the IRB
        protocol covers aggregate consent (e.g., public archives)."""
        bulk = record_consent(
            db_session,
            document.id,
            basis="waiver",
            subject_identifier=None,
        )
        named = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier="N1",
        )
        db_session.commit()
        assert bulk.id != named.id
        assert bulk.subject_identifier is None

    def test_regrant_of_null_subject_updates_same_row(
        self, db_session: Session, document: Document
    ) -> None:
        """Re-granting a NULL-subject consent must land on the
        existing bulk row, not create a second one (that would
        let an operator stack two NULL rows — one active, one
        revoked — causing confusing gate semantics)."""
        a = record_consent(
            db_session,
            document.id,
            basis="waiver",
            subject_identifier=None,
        )
        b = record_consent(
            db_session,
            document.id,
            basis="informed",
            subject_identifier=None,
        )
        db_session.commit()
        assert a.id == b.id

        all_rows = list_consents(db_session, document.id)
        assert len([r for r in all_rows if r.subject_identifier is None]) == 1
        # Basis updated by the regrant.
        assert b.basis == "informed"
