"""Best-effort blob cleanup for document deletion paths.

Ingestion persists original document bytes to object storage.
Every site that hard-deletes ``Document`` rows (or
indirectly cascades them via project / user erasure) must also
delete the corresponding blobs — otherwise PHI / IRB-protected
content outlives the audit trail and HIPAA's "must be deleted"
requirement is silently violated.

Two callers today:

- ``backend/core/ops/retention.py::purge_expired_documents`` —
  scheduled retention sweep over soft-deleted rows.
- ``backend/api/projects/__init__.py::delete_project`` — admin-triggered
  project deletion. ORM cascade drops Document rows; we collect
  their ``original_blob_key`` values first and clean them here.

Best-effort: backend construction failure (S3 misconfigured, disk
full, no boto3) is logged + the function returns 0 deleted. The
DB delete proceeds regardless — orphan blobs are recoverable via
a separate sweep, but a DB row pointing at deleted bytes (or vice
versa) is not. Fail-open ensures the DB stays the source of truth.
"""

from __future__ import annotations

import logging
from typing import Iterable

from backend.modules.object_storage.base import ObjectStorageBackend

logger = logging.getLogger(__name__)


def purge_blob_keys(keys: Iterable[str]) -> int:
    """Delete every non-empty key from the configured object-storage
    backend. Returns the count of successfully-deleted keys.

    Per-key failures (key already gone, transient network error)
    are logged at WARNING and counted as not-deleted; the loop
    continues so a partial outage doesn't leave the bulk of the
    batch un-cleaned.

    Empty / falsy entries in ``keys`` are silently skipped — the
    typical caller is a SQL projection that returns ``None`` for
    the column on legacy rows.
    """
    real_keys = [k for k in keys if k]
    if not real_keys:
        return 0

    try:
        from backend.modules.object_storage.factory import get_object_storage

        backend = get_object_storage()
    except Exception:
        logger.warning(
            "Blob cleanup: object-storage backend unavailable; "
            "%d blob(s) will be orphaned. Run a separate cleanup "
            "once the backend is configured.",
            len(real_keys),
            exc_info=True,
        )
        return 0

    deleted = 0
    for key in real_keys:
        try:
            backend.delete(key)
            deleted += 1
        except Exception:
            logger.warning(
                "Blob cleanup: failed to delete blob %s — orphan blob left in object storage.",
                key,
                exc_info=True,
            )
    return deleted


def purge_blob_keys_strict(keys: Iterable[str]) -> int:
    """Delete every key or raise before the caller removes database evidence."""

    real_keys = sorted({key for key in keys if key})
    if not real_keys:
        return 0
    from backend.modules.object_storage.factory import get_object_storage

    storage = get_object_storage()
    for key in real_keys:
        storage.delete(key)
    return len(real_keys)


def delete_written_keys(
    storage: ObjectStorageBackend,
    keys: Iterable[str],
) -> int:
    """Delete keys created by the current failed storage operation.

    This is compensation, not a project-asset purge: callers pass the exact
    backend and the exact keys they wrote before the operation failed.
    """

    real_keys = list(dict.fromkeys(key for key in keys if key))
    for key in real_keys:
        storage.delete(key)
    return len(real_keys)


__all__ = ["delete_written_keys", "purge_blob_keys", "purge_blob_keys_strict"]
