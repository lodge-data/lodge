"""Object-storage restore drill.

The DR readiness probe reports whether the bucket is *configured*
for durability; this drill proves it actually works. The drill
samples N representative
documents that have an ``original_blob_key`` set, attempts to read
each blob through the configured object-storage backend, and
records per-key outcomes.

Why readability rather than checksum verification:

Lodge stores ``Document.content_hash`` (the sha256 of extracted
*text*) but not the sha256 of the raw bytes at
``original_blob_key``. Retrofitting a blob-hash column would
require backfilling every existing row — out of scope here.
The pragmatic restore drill checks the durability gate that
matters most under DR: if the storage layer can hand the bytes
back, the operator can recover. Silent corruption (data flipped
on disk without a read failure) would slip through, but in
practice S3 / MinIO / local-FS all surface that as an explicit
error rather than returning corrupt bytes.

The wrapper:

1. Picks a uniform random sample of N documents with a non-null
   ``original_blob_key`` (``ORDER BY random() LIMIT N``).
2. For each, attempts ``backend.get(key)``. Counts successes /
   failures separately.
3. Records up to 100 failed-key entries verbatim (key + reason)
   in the row's ``failed_keys`` column for the DR dashboard;
   the count fields stay accurate past the cap so the operator
   sees ``"47 failed"`` even when only 100 are listed.
4. Treats *any* failure as a drill failure — success_count of
   the full sample is the binary signal. Operators tuning N
   downward to reduce S3 costs accept this; missing one blob
   in a sample of 10 is still a drill that didn't pass.

Read-only against the storage layer except for the drill row
itself, which is durable from start to finish so a crashed drill
leaves a row in ``status='running'`` for visibility.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.operations.object_storage_restore_drills import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    ObjectStorageRestoreDrill,
)
from backend.modules.object_storage.base import (
    ObjectNotFoundError,
    ObjectStorageBackend,
)
from backend.modules.object_storage.factory import get_object_storage

logger = logging.getLogger(__name__)


# Default sample size: balances coverage vs. S3 GetObject billing.
# 10 random keys at $0.0004/1k requests is sub-millicent per drill.
# Operators tuning for very large or very small clusters can pass
# their own value via the CLI flag.
DEFAULT_SAMPLE_SIZE = 10

# Hard floor: < 1 sample produces a meaningless drill row, so the
# wrapper rejects it rather than silently rounding up.
_MIN_SAMPLE_SIZE = 1
_MAX_SAMPLE_SIZE = 1000

# Cap on how many failed-key records we persist per row. Beyond
# this, the count fields stay accurate but the verbatim list is
# truncated to keep the JSONB row bounded under runaway-failure
# scenarios (e.g. a totally-broken bucket).
_MAX_FAILED_KEYS_PERSISTED = 100

# Per-blob deadline. A hung S3 GetObject (transient network issue,
# bucket-side rate-limit stall) would otherwise pin the drill row
# in ``status='running'`` forever, blocking every future drill.
# 30s is well past p99 for a healthy bucket and shorter than any
# reasonable LB idle window.
_PER_BLOB_TIMEOUT_S = 30
_MAX_ERROR_TEXT = 8 * 1024


@dataclass(frozen=True)
class FailedKey:
    key: str
    reason: str


@dataclass
class DrillResult:
    sample_size: int
    success_count: int = 0
    failure_count: int = 0
    failed_keys: list[FailedKey] = field(default_factory=list)
    error: Optional[str] = None  # set when the drill couldn't sample

    @property
    def passed(self) -> bool:
        return (
            self.error is None
            and self.failure_count == 0
            and self.success_count == self.sample_size
        )


def _sample_blob_keys(session: Session, sample_size: int) -> list[tuple[uuid.UUID, str]]:
    """Pick a uniform random sample of ``(document_id, blob_key)``
    pairs from documents that have a non-null ``original_blob_key``.

    Postgres' ``random()`` is monotonic-ish and good enough for
    sampling — the drill isn't a statistics test, just a coverage
    probe. Filters out soft-deleted documents so the drill doesn't
    trip over keys that the application would already refuse to
    serve.
    """
    stmt = (
        select(Document.id, Document.original_blob_key)
        .where(Document.original_blob_key.is_not(None))  # type: ignore[union-attr]
        .where(Document.deleted_at.is_(None))  # type: ignore[union-attr]
        .order_by(func.random())
        .limit(sample_size)
    )
    rows = session.execute(stmt).all()
    return [(r[0], r[1]) for r in rows if r[1]]


def _probe_blob(
    backend: ObjectStorageBackend,
    key: str,
    *,
    timeout_seconds: int = _PER_BLOB_TIMEOUT_S,
) -> Optional[str]:
    """Try to read one blob. Returns ``None`` on success; an error
    string suitable for the drill's failed_keys list on failure.

    Wraps ``backend.get(key)`` in a daemon thread with a deadline so
    a hung S3 connection on a single key cannot pin the entire
    drill in ``status='running'`` — the hazard the stuck-row
    clear endpoint exists to recover from. boto3 itself has no
    built-in per-call timeout in the default config; this is the
    wrapper that enforces one.

    Daemon thread (rather than ``concurrent.futures``) is the
    deliberate choice: ``ThreadPoolExecutor`` waits for outstanding
    tasks on context-manager exit, which would defeat the timeout
    when the underlying GET genuinely hangs. The orphaned daemon
    thread exits when its GET eventually completes or when the
    process exits.

    Treats a zero-byte read as a failure: a successful but empty
    GET is operationally indistinguishable from a corrupted
    upload, and Lodge never writes zero-byte documents — so an
    empty result means real corruption.
    """
    box: dict[str, object] = {"data": None, "error": None}

    def runner() -> None:
        try:
            box["data"] = backend.get(key)
        except Exception as exc:  # noqa: BLE001 — backend exceptions vary
            box["error"] = exc

    thread = threading.Thread(target=runner, name=f"blob-probe-{key[:32]}", daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds)
    if thread.is_alive():
        return f"read timed out after {timeout_seconds}s"

    err = box["error"]
    if isinstance(err, ObjectNotFoundError):
        return "object not found: DB blob reference missing in configured object storage"
    if isinstance(err, Exception):
        return f"read failed: {type(err).__name__}"
    data = box["data"]
    if not data:
        return "zero-byte read"
    return None


def run_drill(
    session: Session,
    *,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    should_cancel: Callable[[], bool] | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> DrillResult:
    """Sample N blobs and probe each one. Returns per-key outcomes.

    The drill is *complete* (not partial) under any single backend
    failure: a connection error during sampling produces a
    ``DrillResult`` with ``error`` set rather than a partial
    success_count. Operators reading the row should be able to
    distinguish "drill ran, here's what failed" from "drill
    couldn't run."
    """
    if not (_MIN_SAMPLE_SIZE <= sample_size <= _MAX_SAMPLE_SIZE):
        raise ValueError(
            f"sample_size must be between {_MIN_SAMPLE_SIZE} and "
            f"{_MAX_SAMPLE_SIZE}; got {sample_size}"
        )

    if should_cancel and should_cancel():
        return DrillResult(sample_size=0, error="cancelled before sampling")

    if progress:
        progress("sampling", "Selecting representative document blobs to read back.")
    try:
        sample = _sample_blob_keys(session, sample_size)
    except Exception as exc:  # noqa: BLE001
        return DrillResult(
            sample_size=sample_size,
            error=f"could not sample blob keys: {type(exc).__name__}",
        )

    if not sample:
        # No documents with original_blob_key exist (fresh deploy,
        # or every document is text-only). Not a failure — there
        # is nothing to drill. Operators see this as
        # ``status=success`` with sample_size=0 so the row is
        # still durable evidence that the drill ran.
        return DrillResult(sample_size=0)

    if should_cancel and should_cancel():
        return DrillResult(sample_size=0, error="cancelled before storage probe")

    if progress:
        progress(
            "opening_backend",
            "Opening the configured object-storage backend.",
        )
    try:
        backend = get_object_storage()
    except Exception as exc:  # noqa: BLE001
        return DrillResult(
            sample_size=sample_size,
            error=f"could not get backend: {type(exc).__name__}",
        )

    result = DrillResult(sample_size=len(sample))
    for index, (_doc_id, key) in enumerate(sample, start=1):
        if should_cancel and should_cancel():
            result.error = "cancelled during object-storage probe"
            return result
        if progress:
            progress(
                "probing_objects",
                f"Reading sampled object {index} of {len(sample)} from storage.",
            )
        reason = _probe_blob(backend, key)
        if reason is None:
            result.success_count += 1
        else:
            result.failure_count += 1
            if len(result.failed_keys) < _MAX_FAILED_KEYS_PERSISTED:
                result.failed_keys.append(FailedKey(key=key, reason=reason))
    return result


def record_drill_start(
    session: Session,
    *,
    actor_user_id: Optional[uuid.UUID],
    source: str,
    status: str = STATUS_RUNNING,
) -> ObjectStorageRestoreDrill:
    if source not in (SOURCE_MANUAL, SOURCE_SCHEDULED):
        raise ValueError(f"invalid source {source!r}")
    if status not in (STATUS_QUEUED, STATUS_RUNNING):
        raise ValueError(f"invalid initial status {status!r}")
    row = ObjectStorageRestoreDrill(
        status=status,
        started_at=datetime.now(timezone.utc),
        progress_phase=status,
        progress_message=(
            "Drill is waiting for a worker."
            if status == STATUS_QUEUED
            else "Drill has started."
        ),
        progress_updated_at=datetime.now(timezone.utc),
        actor_user_id=actor_user_id,
        source=source,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def claim_queued_drill(
    session: Session,
    drill_id: uuid.UUID,
) -> ObjectStorageRestoreDrill | None:
    """Move one queued drill to running, returning None if already claimed."""
    row = session.exec(
        select(ObjectStorageRestoreDrill)
        .where(ObjectStorageRestoreDrill.id == drill_id)
        .where(ObjectStorageRestoreDrill.status == STATUS_QUEUED)
        .with_for_update(skip_locked=True)
    ).first()
    if row is None:
        return None
    row.status = STATUS_RUNNING
    row.progress_phase = "worker_claimed"
    row.progress_message = "Worker claimed the object-storage restore drill."
    row.progress_updated_at = datetime.now(timezone.utc)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def record_drill_progress(
    session: Session,
    drill_id: uuid.UUID,
    *,
    phase: str,
    message: str,
) -> None:
    row = session.get(ObjectStorageRestoreDrill, drill_id)
    if row is None:
        logger.error("object-storage drill row %s vanished before progress update", drill_id)
        return
    if row.status == STATUS_CANCELLED:
        return
    row.progress_phase = phase[:64]
    row.progress_message = message[:_MAX_ERROR_TEXT]
    row.progress_updated_at = datetime.now(timezone.utc)
    session.add(row)
    session.commit()


def cancel_drill(
    session: Session,
    drill_id: uuid.UUID,
    *,
    message: str = "Object-storage restore drill cancelled by an administrator.",
) -> ObjectStorageRestoreDrill | None:
    row = session.exec(
        select(ObjectStorageRestoreDrill)
        .where(ObjectStorageRestoreDrill.id == drill_id)
        .where(col(ObjectStorageRestoreDrill.status).in_([STATUS_QUEUED, STATUS_RUNNING]))
        .with_for_update(skip_locked=True)
    ).first()
    if row is None:
        return None
    now = datetime.now(timezone.utc)
    row.status = STATUS_CANCELLED
    row.finished_at = now
    row.progress_phase = "cancelled"
    row.progress_message = message[:_MAX_ERROR_TEXT]
    row.progress_updated_at = now
    row.error_text = message[:_MAX_ERROR_TEXT]
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def record_drill_finish(
    session: Session,
    drill_id: uuid.UUID,
    *,
    result: DrillResult,
) -> None:
    row = session.get(ObjectStorageRestoreDrill, drill_id)
    if row is None:
        logger.error("object-storage drill row %s vanished before finalize", drill_id)
        return
    if row.status == STATUS_CANCELLED:
        return

    row.finished_at = datetime.now(timezone.utc)
    row.sample_size = result.sample_size
    row.success_count = result.success_count
    row.failure_count = result.failure_count
    row.failed_keys = (
        [{"key": fk.key, "reason": fk.reason} for fk in result.failed_keys]
        if result.failed_keys
        else None
    )
    row.error_text = result.error
    row.status = STATUS_SUCCESS if result.passed else STATUS_FAILURE
    if result.passed:
        row.progress_phase = "complete"
        row.progress_message = "Object-storage restore drill read every sampled object."
    else:
        row.progress_phase = "failed"
        row.progress_message = result.error or (
            f"{result.failure_count} of {result.sample_size} sampled objects failed."
        )
    row.progress_updated_at = row.finished_at
    session.add(row)
    session.commit()


def list_drills(session: Session, *, limit: int = 50) -> list[ObjectStorageRestoreDrill]:
    if limit < 1:
        raise ValueError("limit must be >= 1")
    return list(
        session.scalars(
            select(ObjectStorageRestoreDrill)
            .order_by(ObjectStorageRestoreDrill.started_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        ).all()
    )


__all__ = [
    "DEFAULT_SAMPLE_SIZE",
    "DrillResult",
    "FailedKey",
    "STATUS_CANCELLED",
    "claim_queued_drill",
    "cancel_drill",
    "list_drills",
    "record_drill_finish",
    "record_drill_progress",
    "record_drill_start",
    "run_drill",
]
