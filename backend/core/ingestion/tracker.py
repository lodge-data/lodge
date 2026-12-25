"""
File tracking using the Document model.

Determines whether a file needs (re-)processing by comparing content hashes,
and records processing results back to the database.
"""

import hashlib
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, select

from backend.models.documents.documents import Document
from backend.models.projects.projects import get_project_tenant_id

logger = logging.getLogger(__name__)

# Sentinel for "caller did not supply a tenant" — distinct from an explicit
# None, which a NULL-tenant project's pipeline legitimately passes.
_TENANT_UNSET = object()


def compute_hash(data: bytes) -> str:
    """Return the SHA-256 hex digest of raw file bytes."""
    return hashlib.sha256(data).hexdigest()


def find_existing(session: Session, source_path: str, project_id: uuid.UUID) -> Optional[Document]:
    """Look up an existing Document by source_path scoped to a project."""
    statement = select(Document).where(
        Document.source_path == source_path,
        Document.project_id == project_id,
    )
    return session.exec(statement).first()


def needs_processing(
    session: Session,
    source_path: str,
    project_id: uuid.UUID,
    content_hash: str,
) -> tuple[bool, Optional[Document]]:
    """Decide whether a file needs (re-)processing.

    Looks up the existing document scoped to the project and returns a tuple of
    (needs_processing, existing_document).

    Processing is needed if:
    - No existing document (new file)
    - Content hash changed (file modified)
    - Previous processing failed transiently (retry)
    - The existing document was deleted or archived in Lodge (bring it back)
    - Document is stuck in "pending" — it was staged (row + source
      blob persisted) but partition/chunk/embed never completed. The
      deferred upload path stages docs as "pending" before the worker
      picks them up, and a crash mid-inline-ingest leaves the same
      state; both must be processable on the next attempt rather
      than skipped as "unchanged".

    Explicitly NOT reprocessed:
    - processing_status == "skipped_permanent" and the content hash is
      unchanged — admin or auto-classifier marked this exact payload as
      a permanent failure (quality filter, 403, content rejection). If
      the source bytes changed, retry so corrected files and connector
      extractor fixes can repair previously empty rows.
    """
    existing = find_existing(session, source_path, project_id)
    if existing is None:
        return True, None
    if existing.deleted_at is not None or existing.archived_at is not None:
        return True, existing
    if existing.processing_status == "skipped_permanent":
        return existing.content_hash != content_hash, existing
    if existing.processing_status in ("pending", "pending_embedding", "failed"):
        return True, existing
    return existing.content_hash != content_hash, existing


def record_processed(
    session: Session,
    source_path: str,
    title: str,
    mime_type: str,
    project_id: uuid.UUID,
    content_hash: str,
    chunk_count: int,
    processing_status: str = "complete",
    *,
    kind: str = "text",
    connector_config_id: Optional[uuid.UUID] = None,
    extra_metadata: Optional[dict] = None,
    processing_error: Optional[str] = None,
    snapshot_on_complete: bool = True,
    tenant_id: Any = _TENANT_UNSET,
) -> Document:
    """Create or update a Document record after processing.

    If a Document with the given source_path already exists, it is updated
    in place.  Otherwise a new record is created.

    ``tenant_id``: the owning project's tenant. Callers that already hold it
    (the batch pipeline fetches it once per run) pass it to skip the per-call
    lookup; when unset it is derived from ``project_id``.
    """
    doc = find_existing(session, source_path, project_id)
    if doc is not None:
        # Inside a branch the match may be Main's document: re-ingesting it there
        # updates a branch working copy, never Main's row. Deferred import:
        # backend.core must not import backend.modules at module import time.
        from backend.modules.project_branches.copy_on_write import ensure_working_copy

        doc = ensure_working_copy(
            session,
            doc,
            resource_kind="document",
            display_name=doc.title or doc.source_path or str(doc.id),
        )
    now = datetime.now(timezone.utc)
    # Truncate aggressively so a single misbehaving handler dumping a
    # multi-MB stack trace can't bloat the documents table.
    truncated_error = processing_error[:1024] if processing_error else None
    # Clear the error column on a clean retry — sticky errors would
    # mislead the admin UI into reporting a long-fixed failure.
    error_to_persist = (
        truncated_error
        if processing_status in ("failed", "skipped_permanent", "pending_embedding")
        else None
    )

    # Documents carry their project's tenant from birth: rows without it are
    # invisible to every tenant-scoped read (contract compile, resolution
    # contracts, batch scope), which silently degrades extraction to
    # entities-only and hides the document from operator tooling.
    if tenant_id is _TENANT_UNSET:
        tenant_id = get_project_tenant_id(session, project_id) if project_id else None

    if doc is None:
        doc = Document(
            title=title,
            source_path=source_path,
            mime_type=mime_type,
            project_id=project_id,
            tenant_id=tenant_id,
            content_hash=content_hash,
            chunk_count=chunk_count,
            processing_status=processing_status,
            processing_error=error_to_persist,
            kind=kind,
            connector_config_id=connector_config_id,
            extra_metadata=extra_metadata,
        )
        session.add(doc)
    else:
        doc.title = title
        doc.mime_type = mime_type
        doc.project_id = project_id
        if doc.tenant_id is None and tenant_id is not None:
            doc.tenant_id = tenant_id
        doc.content_hash = content_hash
        doc.chunk_count = chunk_count
        doc.processing_status = processing_status
        doc.processing_error = error_to_persist
        doc.kind = kind
        doc.connector_config_id = connector_config_id
        if extra_metadata is not None:
            doc.extra_metadata = extra_metadata
        # Re-ingesting a deleted or archived document brings that same row
        # back rather than leaving the new content hidden.
        doc.deleted_at = None
        doc.archived_at = None
        doc.updated_at = now
        session.add(doc)

    session.commit()
    session.refresh(doc)
    logger.info(
        "Recorded document %s (%s) with %d chunks [%s/%s]",
        doc.id,
        source_path,
        chunk_count,
        kind,
        processing_status,
    )

    # Snapshot-on-write: capture a new AssetVersion only when the
    # document reaches its terminal "complete" state. Pending →
    # pending writes during ingest would generate noise snapshots;
    # complete is the single transition that corresponds to "this
    # is what the document looks like now, worth archiving". A
    # SAVEPOINT scopes the rollback so a snapshot failure leaves
    # the committed Document row intact.
    if processing_status == "complete" and snapshot_on_complete:
        try:
            from backend.modules.versions import snapshot_document

            with session.begin_nested():
                snapshot_document(session, doc.id, label="processed")
            session.commit()
        except Exception:  # noqa: BLE001
            logger.exception("failed to record asset_version snapshot for document=%s", doc.id)

    if connector_config_id is not None:
        try:
            from backend.core.connectors.lineage.emission import emit_connector_output_lineage
            from backend.modules.assets import AssetKind

            with session.begin_nested():
                emit_connector_output_lineage(
                    session,
                    connector_config_id=connector_config_id,
                    project_id=project_id,
                    downstream_kind=AssetKind.DOCUMENT,
                    downstream_id=doc.id,
                    source_path=source_path,
                    source_filename=title,
                )
            session.commit()
        except Exception:  # noqa: BLE001
            logger.exception("failed to emit connector lineage for document=%s", doc.id)

    return doc
