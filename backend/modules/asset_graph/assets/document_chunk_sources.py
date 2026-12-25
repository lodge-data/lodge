"""Source readers for the ``document.chunks`` asset."""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Optional

from sqlmodel import col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageError

logger = logging.getLogger(__name__)

SOURCE_BLOB = "from_blob"
SOURCE_LEGACY = "from_existing_chunks"

# Strict shape guard for ``Document.original_blob_key``. The write path
# produces ``documents/<project_uuid>/<document_uuid>.bin``; anything else
# falls back to legacy chunk text instead of reaching object storage.
BLOB_KEY_RE = re.compile(
    r"^documents/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.bin$"
)


def try_read_original_bytes(document: Document) -> Optional[bytes]:
    """Fetch original document bytes when object storage has them."""
    if not document.original_blob_key:
        return None
    if not BLOB_KEY_RE.fullmatch(document.original_blob_key):
        logger.warning(
            "document.chunks: original_blob_key for doc %s fails shape check; "
            "falling back to join+rechunk.",
            document.id,
        )
        return None
    try:
        from backend.modules.object_storage.factory import get_object_storage

        backend = get_object_storage()
    except Exception:
        logger.warning(
            "document.chunks: object-storage backend unavailable for doc %s; "
            "falling back to join+rechunk on existing chunks.",
            document.id,
            exc_info=True,
        )
        return None
    try:
        return backend.get(document.original_blob_key)
    except ObjectNotFoundError:
        logger.warning(
            "document.chunks: original_blob_key %s for doc %s missing in "
            "backend (orphan pointer); falling back to join+rechunk.",
            document.original_blob_key,
            document.id,
        )
        return None
    except ObjectStorageError:
        logger.warning(
            "document.chunks: backend.get failed for doc %s; falling back to join+rechunk.",
            document.id,
            exc_info=True,
        )
        return None


def document_text(session: Any, document_id: uuid.UUID) -> str:
    """Reassemble a document's text from its existing chunks."""
    stmt = (
        select(DocumentChunk.content)
        .where(col(DocumentChunk.document_id) == document_id)
        .order_by(col(DocumentChunk.chunk_index).asc())
    )
    parts = [row[0] for row in session.execute(stmt).all()]
    return " ".join(parts)

