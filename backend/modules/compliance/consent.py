"""Document consent service.

Thin helpers over :class:`DocumentConsent` rows: grant, revoke,
list, and the read-path gate :func:`has_any_revoked_consent`.

Business rules:

- Granting is idempotent on ``(document_id, subject_identifier)``
  — re-grant with a new ``granted_at`` updates the existing row and
  clears ``revoked_at`` (treating the operator as deliberately
  reinstating the subject). Collisions raise
  :class:`ConsentRecordError` with a specific message so callers
  can map to HTTP 409 if they want stricter semantics.
- Revoking is idempotent: a second revoke of the same row is a
  no-op (no exception, no timestamp churn). This avoids the
  operational footgun where an admin clicks Revoke twice and the
  second click errors.
- The gate never raises on "document not found" or "no consents" —
  both are the ungated default (no restriction recorded → access
  proceeds). Only an existing row with ``revoked_at IS NOT NULL``
  trips the gate.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlmodel import Session

from backend.models.documents.consents import DocumentConsent
from backend.models.documents.documents import Document, document_parent_tenant_id

logger = logging.getLogger(__name__)


class ConsentRecordError(Exception):
    """Raised for invalid grant/revoke operations that the caller
    should surface as 4xx (e.g. revoking a row that doesn't belong
    to the named document). Distinct from plain ValueError so the
    endpoint layer can catch it specifically."""


def record_consent(
    session: Session,
    document_id: uuid.UUID,
    *,
    basis: str,
    subject_identifier: Optional[str] = None,
    granted_at: Optional[datetime] = None,
    notes: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
) -> DocumentConsent:
    """Grant or re-grant consent. Idempotent on
    ``(document_id, subject_identifier)``: re-granting updates the
    existing row's ``granted_at`` + clears any prior revocation.

    Caller owns the transaction; we add + flush so the caller sees
    the row id immediately, but never commit.
    """
    if not basis or not basis.strip():
        raise ConsentRecordError("basis is required")
    when = granted_at or datetime.now(timezone.utc)
    # Look up existing row by (document_id, subject_identifier). The
    # ``IS NOT DISTINCT FROM`` idiom handles the NULL-identifier
    # "bulk consent" case cleanly.
    stmt = select(DocumentConsent).where(
        DocumentConsent.document_id == document_id,
        DocumentConsent.subject_identifier.is_not_distinct_from(  # type: ignore[attr-defined]
            subject_identifier
        ),
    )
    existing = session.execute(stmt).scalars().first()
    if existing is not None:
        existing.granted_at = when
        existing.revoked_at = None
        existing.revocation_reason = None
        existing.basis = basis.strip()
        if notes is not None:
            existing.notes = notes
        session.add(existing)
        session.flush()
        return existing
    document = session.get(Document, document_id)
    row = DocumentConsent(
        document_id=document_id,
        tenant_id=(document_parent_tenant_id(session, document) if document is not None else None),
        subject_identifier=subject_identifier,
        basis=basis.strip(),
        granted_at=when,
        notes=notes,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


def revoke_consent(
    session: Session,
    document_id: uuid.UUID,
    consent_id: uuid.UUID,
    *,
    reason: Optional[str] = None,
    now: Optional[datetime] = None,
) -> DocumentConsent:
    """Revoke a consent row. Idempotent — a second revoke call
    returns the existing row without timestamp churn.

    Raises :class:`ConsentRecordError` if ``consent_id`` doesn't
    exist OR doesn't belong to ``document_id`` (defense-in-depth
    against URL-ID swap attacks). The two conditions produce the
    same error message to avoid turning the endpoint into a
    consent-existence oracle on bare UUIDs.
    """
    row = session.get(DocumentConsent, consent_id)
    if row is None or row.document_id != document_id:
        raise ConsentRecordError("Consent record not found for this document")
    if row.revoked_at is not None:
        # Already revoked — idempotent no-op. The first revocation's
        # `revoked_at` + `revocation_reason` are the compliance-
        # relevant pair; allowing a second call to overwrite the
        # reason would decouple it from the timestamp and break
        # audit integrity (an auditor reading the row can't tell
        # which revocation-wall-clock the stored reason belongs to).
        # Same reason on a replay is a no-op; a DIFFERENT reason is
        # a client bug — raise so the caller is forced to go through
        # a dedicated "update revocation reason" code path rather
        # than sneaking the change in via revoke().
        if reason is not None and reason != row.revocation_reason:
            raise ConsentRecordError(
                "Consent already revoked; cannot change revocation_reason "
                "via revoke() — the first revocation's reason is the "
                "compliance-relevant one"
            )
        return row
    row.revoked_at = now or datetime.now(timezone.utc)
    row.revocation_reason = reason
    session.add(row)
    session.flush()
    return row


def list_consents(session: Session, document_id: uuid.UUID) -> list[DocumentConsent]:
    """Return all consent rows for a document, newest-granted first."""
    stmt = (
        select(DocumentConsent)
        .where(DocumentConsent.document_id == document_id)
        .order_by(DocumentConsent.granted_at.desc())  # type: ignore[attr-defined]
    )
    return list(session.execute(stmt).scalars().all())


def revoked_document_ids(session: Session, document_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Return the subset of ``document_ids`` that have any revoked
    consent row.

    Used by the RAG + semantic-search endpoints to filter out chunks
    from withdrawn documents in one batched round-trip — otherwise
    each hit in a ``top_k=20`` response would trigger its own gate
    query. Empty input → empty set (no DB call).
    """
    if not document_ids:
        return set()
    stmt = (
        select(DocumentConsent.document_id)
        .where(
            DocumentConsent.document_id.in_(document_ids),  # type: ignore[attr-defined]
            DocumentConsent.revoked_at.is_not(None),  # type: ignore[attr-defined]
        )
        .distinct()
    )
    return {row for row in session.execute(stmt).scalars().all() if row is not None}


def has_any_revoked_consent(session: Session, document_id: uuid.UUID) -> bool:
    """Return True if the document has ANY consent row with
    ``revoked_at IS NOT NULL``.

    This is the read-path gate. Documents with NO consent rows at
    all are ungated (assumption: nothing recorded → no restriction
    declared → ordinary access controls still apply). Documents
    with only active (un-revoked) consent rows are also ungated.

    Only the presence of at least one revoked-consent row flips
    the gate. The LIMIT 1 keeps the check cheap on documents with
    hundreds of subjects.
    """
    stmt = (
        select(DocumentConsent.id)
        .where(
            DocumentConsent.document_id == document_id,
            DocumentConsent.revoked_at.is_not(None),  # type: ignore[attr-defined]
        )
        .limit(1)
    )
    return session.execute(stmt).first() is not None


__all__ = [
    "ConsentRecordError",
    "has_any_revoked_consent",
    "list_consents",
    "record_consent",
    "revoke_consent",
    "revoked_document_ids",
]
