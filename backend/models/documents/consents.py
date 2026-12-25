"""Per-document consent tracking.

Research documents frequently capture data from named subjects
(interview transcripts, survey responses, focus-group recordings,
clinical notes). Consent is given per-subject, not per-document,
and a subject can revoke consent at any time — at which point the
document must stop being served to researchers per the original
IRB protocol.

Model shape:

- One row per ``(document_id, subject_identifier)``. The identifier
  is a caller-defined string (participant code, subject ID, email
  hash — whatever the IRB protocol specifies). We do NOT store
  subject PII here directly; that's the researcher's responsibility
  in a controlled store.
- ``granted_at`` is required on create; ``revoked_at`` is null
  until revocation.
- ``basis`` is a short code (``informed`` / ``waiver`` /
  ``parental`` / ``assent`` etc.) and ``notes`` is freeform; both
  advisory, never used as access input.
- Uniqueness enforced via composite unique on
  ``(document_id, subject_identifier)`` with ``nulls_not_distinct``
  so a "bulk consent without named subjects" row can coexist with
  named rows.

Access gate semantics:

The read-path gate (:func:`has_any_revoked_consent`) returns
``True`` if ANY consent row for the document carries a
non-null ``revoked_at``. The document is then withdrawn from
researcher access with a 403 — matching the "consent governs
access" framing of 45 CFR §46.109.

Distinct from :mod:`backend.modules.compliance.irb`: the IRB gate
is a project-level compliance check (protocol expired → nothing
new can be added); the consent gate is a document-level withdrawal
signal (one subject pulled → that document goes offline even while
the rest of the project keeps running).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class DocumentConsent(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One consent record per (document, subject)."""

    __tablename__ = "document_consents"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "subject_identifier",
            name="uq_document_consent_subject",
            # ``nulls_not_distinct`` so a single "bulk consent" row
            # with ``subject_identifier=NULL`` can coexist with any
            # number of named-subject rows without colliding.
            postgresql_nulls_not_distinct=True,
        ),
    )

    # Nullable FK: document deletion sets to NULL rather than
    # cascading so the consent audit survives the data. See
    # migration 0078 for the rationale.
    document_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="documents.id", index=True, nullable=True
    )
    # Caller-opaque. Typical values: participant code, hashed email,
    # IRB-assigned subject ID. Length-bounded so we don't accept
    # paragraphs disguised as identifiers.
    subject_identifier: Optional[str] = Field(default=None, max_length=256)
    basis: str = Field(max_length=64)
    granted_at: datetime = Field()
    revoked_at: Optional[datetime] = Field(default=None, index=True)
    revocation_reason: Optional[str] = Field(default=None, max_length=512)
    notes: Optional[str] = Field(default=None, max_length=2048)
    # Actor who recorded the consent / revocation (for audit).
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


class DocumentConsentCreate(SQLModel):
    """Request body for ``POST /documents/{id}/consents``."""

    subject_identifier: Optional[str] = Field(default=None, max_length=256)
    basis: str = Field(max_length=64)
    granted_at: Optional[datetime] = None
    notes: Optional[str] = Field(default=None, max_length=2048)


class DocumentConsentRevoke(SQLModel):
    """Request body for ``POST /documents/{id}/consents/{consent_id}/revoke``.

    ``reason`` is optional — not every revocation has one, and
    forcing a reason encourages boilerplate ("N/A"). Stored only
    so future compliance audits can see the researcher's own
    bookkeeping."""

    reason: Optional[str] = Field(default=None, max_length=512)


class DocumentConsentRead(SQLModel):
    """Response payload for a single consent row."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    document_id: uuid.UUID
    subject_identifier: Optional[str]
    basis: str
    granted_at: datetime
    revoked_at: Optional[datetime]
    revocation_reason: Optional[str]
    notes: Optional[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
