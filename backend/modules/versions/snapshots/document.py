"""Document snapshot recorder.

Captures a point-in-time snapshot of a :class:`Document` into the
generic :class:`AssetVersion` store. Snapshot payload:

::

    {
      "document_id": "uuid",
      "project_id": "uuid" | null,
      "title": "...",
      "source_path": "...",
      "mime_type": "...",
      "content_hash": "..." | null,
      "chunk_count": int,
      "processing_status": "active" | "pending" | ...,
      "kind": "text" | "structured" | "media",
      "extra_metadata": {...} | null,
      "connector_config_id": "uuid" | null,
      "archived_at": "iso" | null,
      "deleted_at": "iso" | null,
      "chunk_sample": [{"chunk_index": 0, "content_excerpt": "..."}, ...],
      "chunk_excerpt_chars": int,
      "chunk_sample_truncated": bool
    }

Full chunk text can be very large (a single document might produce
hundreds of 1000-token chunks), so ``chunk_sample`` caps at
``DEFAULT_SAMPLE_CHUNKS`` chunks × ``DEFAULT_EXCERPT_CHARS`` per
chunk. The sample is enough for diff + audit; full chunk dumps
live with the object-storage backend, which is also what backs
document restore via v1+ of the text payload.

Callers: wire into the document ingest path so every upload /
processing-complete transition lands a new version. Manual pinning
via ``POST /api/documents/{id}/versions``.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from sqlalchemy import asc
from sqlmodel import Session, col, select

from backend.models.assets.versions import AssetVersion
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import AssetVersionError, create_version
from backend.modules.versions.snapshots.locking import locked_snapshot_source

logger = logging.getLogger(__name__)

# Up to 50 chunks × 500 chars ~= 25 KB text per snapshot. A
# research corpus document of 500 chunks × 1000 tokens would have
# its first 50 chunks captured — enough to eyeball the coding
# changes or verify the ingest landed the right document. Larger
# excerpts burn JSONB row size for marginal reviewer benefit.
DEFAULT_SAMPLE_CHUNKS = 50
DEFAULT_EXCERPT_CHARS = 500

# Hard ceilings even if a caller passes absurd values.
MAX_SAMPLE_CHUNKS = 500
MAX_EXCERPT_CHARS = 4_000


class DocumentSnapshotError(AssetVersionError):
    """Raised when a document snapshot can't be built (row missing,
    chunk read failure). Separate type so the ingest hook can
    swallow snapshot errors without catching unrelated failures."""


def build_document_snapshot(
    session: Session,
    document: Document,
    *,
    sample_chunks: int = DEFAULT_SAMPLE_CHUNKS,
    excerpt_chars: int = DEFAULT_EXCERPT_CHARS,
) -> dict[str, Any]:
    """Read the document's metadata + a chunk sample into a
    JSON-serializable dict. Pure apart from the session read;
    does not mutate any row.
    """
    sample_chunks = max(1, min(int(sample_chunks), MAX_SAMPLE_CHUNKS))
    excerpt_chars = max(50, min(int(excerpt_chars), MAX_EXCERPT_CHARS))

    chunk_stmt = (
        select(DocumentChunk)
        .where(col(DocumentChunk.document_id) == document.id)
        .order_by(asc(col(DocumentChunk.chunk_index)))
        .limit(sample_chunks)
    )
    chunk_sample: list[dict[str, Any]] = []
    try:
        rows = session.scalars(chunk_stmt).all()
        for chunk in rows:
            text = chunk.content or ""
            chunk_sample.append(
                {
                    "chunk_index": int(chunk.chunk_index),
                    "token_count": int(chunk.token_count or 0),
                    "metadata_json": dict(chunk.metadata_json or {}),
                    "content_excerpt": text[:excerpt_chars],
                    "excerpt_truncated": len(text) > excerpt_chars,
                }
            )
    except Exception as exc:  # noqa: BLE001
        # If the chunks table read fails (corrupted row, table
        # missing from a partial migration), capture the
        # metadata anyway — losing excerpts on a broken document
        # is better than losing the whole audit row.
        logger.warning(
            "Chunk sample read failed for document %s: %s",
            document.id,
            exc,
        )

    # Direct observation from the query: LIMIT N guarantees at
    # most N rows, so a full batch signals possible truncation.
    # Don't couple to ``document.chunk_count`` — that's an
    # application-maintained counter that can drift when chunks
    # are added or removed without a metadata update (same class
    # of bug fixed in the datatable snapshot recorder).
    chunk_sample_truncated = len(chunk_sample) == sample_chunks
    element_stmt = (
        select(DocumentElement)
        .where(col(DocumentElement.document_id) == document.id)
        .order_by(asc(col(DocumentElement.element_index)))
        .limit(sample_chunks)
    )
    element_sample: list[dict[str, Any]] = []
    try:
        element_rows = session.scalars(element_stmt).all()
        for element in element_rows:
            text = element.text or ""
            element_sample.append(
                {
                    "element_index": int(element.element_index),
                    "element_id": element.element_id,
                    "element_type": element.element_type,
                    "section_path": list(element.section_path or []),
                    "page_number": element.page_number,
                    "metadata_json": dict(element.metadata_json or {}),
                    "text_excerpt": text[:excerpt_chars],
                    "excerpt_truncated": len(text) > excerpt_chars,
                }
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Element sample read failed for document %s: %s",
            document.id,
            exc,
        )
    element_sample_truncated = len(element_sample) == sample_chunks

    return {
        "document_id": str(document.id),
        "project_id": str(document.project_id) if document.project_id else None,
        "title": document.title,
        "source_path": document.source_path,
        "mime_type": document.mime_type,
        "content_hash": document.content_hash,
        "chunk_count": int(document.chunk_count or 0),
        "processing_status": document.processing_status,
        "kind": document.kind,
        "extra_metadata": dict(document.extra_metadata) if document.extra_metadata else None,
        "connector_config_id": str(document.connector_config_id)
        if document.connector_config_id
        else None,
        "archived_at": document.archived_at.isoformat() if document.archived_at else None,
        "deleted_at": document.deleted_at.isoformat() if document.deleted_at else None,
        "chunk_sample": chunk_sample,
        "chunk_sample_limit": sample_chunks,
        "chunk_excerpt_chars": excerpt_chars,
        "chunk_sample_truncated": chunk_sample_truncated,
        "structure": (document.extra_metadata or {}).get("structure", {}),
        "element_sample": element_sample,
        "element_sample_truncated": element_sample_truncated,
    }


def snapshot_document(
    session: Session,
    document_id: uuid.UUID,
    *,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
    sample_chunks: int = DEFAULT_SAMPLE_CHUNKS,
    excerpt_chars: int = DEFAULT_EXCERPT_CHARS,
) -> AssetVersion:
    """Build and persist a snapshot of the document. Caller owns
    the outer transaction; this function flushes but does not
    commit."""
    document = locked_snapshot_source(session, Document, document_id, AssetKind.DOCUMENT)
    if document is None:
        raise DocumentSnapshotError(f"Document {document_id} not found")
    snapshot = build_document_snapshot(
        session,
        document,
        sample_chunks=sample_chunks,
        excerpt_chars=excerpt_chars,
    )
    return create_version(
        session,
        AssetKind.DOCUMENT,
        document_id,
        snapshot,
        label=label,
        actor_id=actor_id,
    )


__all__ = [
    "DEFAULT_EXCERPT_CHARS",
    "DEFAULT_SAMPLE_CHUNKS",
    "DocumentSnapshotError",
    "MAX_EXCERPT_CHARS",
    "MAX_SAMPLE_CHUNKS",
    "build_document_snapshot",
    "snapshot_document",
]
