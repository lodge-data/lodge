"""Data retention and purge for soft-deleted rows.

Models that use `SoftDeleteMixin` write `deleted_at = utcnow()` instead of
calling `session.delete()`. This module provides the counterpart purge
operation that hard-deletes rows whose `deleted_at` is older than the
configured retention window (default 30 days, override via
`LODGE_RETENTION_DAYS`).

The scheduled retention task calls this helper daily. Admins can also
trigger the same purge explicitly via `POST /admin/retention/purge`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete as sa_delete
from sqlalchemy import select as sa_select
from sqlmodel import Session

from backend.config import settings
from backend.models.documents.documents import Document, DocumentChunk

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PurgeResult:
    """Summary of a single purge run."""

    cutoff: datetime
    documents_purged: int
    chunks_purged: int


def _cutoff(now: datetime, retention_days: int) -> datetime:
    """Return the oldest deleted_at that is still within the retention window."""
    return now - timedelta(days=retention_days)


def purge_expired_documents(session: Session, *, now: datetime | None = None) -> PurgeResult:
    """Hard-delete documents whose deleted_at is older than the retention window.

    Also deletes the chunks that belong to those documents. Vector embeddings
    in pgvector referenced by the deleted chunks are NOT deleted here — those
    are managed by the VectorStore abstraction and should be cleaned up in a
    follow-up sweep.
    """
    from backend.core.project_branches.namespace import assert_main_branch_external_mutation

    assert_main_branch_external_mutation("retention purge")
    current = now or datetime.now(timezone.utc)
    cutoff = _cutoff(current, settings.retention_days)

    # Read both id AND original_blob_key so we can clean
    # the object-storage backend BEFORE we drop the DB row. Without
    # this, blobs containing PHI / IRB-protected content would
    # outlive the row that pointed at them — observable as orphaned
    # files in S3 / on disk that the audit trail no longer
    # references. HIPAA's "must be deleted" requirement is on the
    # data, not just the row.
    expired_stmt = sa_select(Document.id, Document.original_blob_key).where(  # type: ignore[call-overload]
        Document.deleted_at.is_not(None),  # type: ignore[union-attr]
        Document.deleted_at < cutoff,  # type: ignore[operator]
    )
    expired_rows = list(session.execute(expired_stmt).all())

    if not expired_rows:
        return PurgeResult(cutoff=cutoff, documents_purged=0, chunks_purged=0)

    expired_ids = [row[0] for row in expired_rows]
    blob_keys = [row[1] for row in expired_rows if row[1]]

    chunk_count_stmt = sa_select(DocumentChunk.id).where(  # type: ignore[call-overload]
        DocumentChunk.document_id.in_(expired_ids)  # type: ignore[attr-defined]
    )
    chunk_rows = session.execute(chunk_count_stmt).scalars().all()
    chunk_count = len(list(chunk_rows))

    # Delete blobs first. Each delete is best-effort: if the
    # backend rejects (network error, permission), log + continue.
    # The DB row gets deleted regardless — leaving an orphan blob
    # is recoverable via a separate sweep; leaving an orphan DB
    # row pointing at deleted bytes is not.
    from backend.modules.object_storage.cleanup import purge_blob_keys

    blobs_deleted = purge_blob_keys(blob_keys)

    session.execute(
        sa_delete(DocumentChunk).where(
            DocumentChunk.document_id.in_(expired_ids)  # type: ignore[attr-defined]
        )
    )
    session.execute(
        sa_delete(Document).where(
            Document.id.in_(expired_ids)  # type: ignore[attr-defined]
        )
    )
    session.commit()

    logger.info(
        "Retention purge: %d documents + %d chunks + %d blobs removed (cutoff=%s)",
        len(expired_ids),
        chunk_count,
        blobs_deleted,
        cutoff.isoformat(),
    )
    return PurgeResult(
        cutoff=cutoff,
        documents_purged=len(expired_ids),
        chunks_purged=chunk_count,
    )
