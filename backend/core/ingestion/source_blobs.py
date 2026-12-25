"""Source blob persistence for file-shaped ingests."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.documents.documents import Document
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.object_storage.base import ObjectStorageBackend

logger = logging.getLogger(__name__)

SOURCE_BLOB_ERROR = "source_blob_persistence_failed"


class SourceBlobPersistenceError(RuntimeError):
    """Raised when an ingest cannot preserve its source file bytes."""


def source_blob_key(*, project_id: uuid.UUID, document_id: uuid.UUID) -> str:
    """Return the object-storage key for one Document's source bytes."""

    return f"documents/{project_id}/{document_id}.bin"


def persist_source_blob(
    *,
    session: Session,
    document_id: uuid.UUID,
    project_id: uuid.UUID,
    data: bytes,
    mime_type: str,
    object_storage: ObjectStorageBackend | None,
) -> str:
    """Write source bytes and stamp ``Document.original_blob_key``.

    New file-shaped ingests treat this as a required invariant. Legacy rows may
    still have ``original_blob_key`` set to ``NULL``, but new successful ingests
    must not.
    """

    from backend.core.security.malware import scan_bytes

    scan_bytes(data)
    if object_storage is None:
        raise SourceBlobPersistenceError("object storage is not configured")

    # Resolve and copy before the put: a scope violation raised after the write
    # would strand the blob with no row referencing it, and the copy's own id
    # is what the key has to name.
    doc = writable_document(session, document_id)
    if doc is not None:
        document_id = doc.id

    key = source_blob_key(project_id=project_id, document_id=document_id)
    try:
        tenant_id = get_project_tenant_id(session, project_id)
        with tenant_scope(tenant_id):
            object_storage.put(key, data, content_type=mime_type)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to persist source blob for document %s; ingest cannot complete.",
            document_id,
            exc_info=True,
        )
        raise SourceBlobPersistenceError("object storage write failed") from exc

    if doc is not None:
        doc.original_blob_key = key
        session.add(doc)
    return key


def writable_document(session: Session, document_id: uuid.UUID) -> Document | None:
    """Return the Document row the checked-out scope may write, or None.

    Deferred import: backend.core must not import backend.modules at module
    import time.
    """

    from backend.core.ontology.branch_scope import visible_scoped_row_or_none
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    doc = visible_scoped_row_or_none(session, Document, document_id)
    if doc is None:
        return None
    return ensure_working_copy(
        session,
        doc,
        resource_kind="document",
        display_name=doc.title or doc.source_path or str(doc.id),
    )


def mark_source_blob_failed(session: Session, document_id: uuid.UUID) -> None:
    """Mark a staged Document failed because its source blob was not stored."""

    doc = writable_document(session, document_id)
    if doc is None:
        return
    doc.processing_status = "failed"
    doc.processing_error = SOURCE_BLOB_ERROR
    doc.chunk_count = 0
    session.add(doc)


__all__ = [
    "SOURCE_BLOB_ERROR",
    "SourceBlobPersistenceError",
    "mark_source_blob_failed",
    "persist_source_blob",
    "source_blob_key",
    "writable_document",
]
