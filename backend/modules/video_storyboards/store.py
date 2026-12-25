"""Storyboard row lifecycle: request, claim, finish, fail.

Every transition is one conditional UPDATE, so concurrent viewers and a
re-queued worker cannot both act on the same generation. ``generation_token``
names the generation allowed to finish a row; requeueing rotates it, and a
worker holding an older token finds its claim refused and does nothing.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import ColumnElement, Table, and_, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col

from backend.models.file_asset import FileAsset
from backend.models.video_storyboards import VideoStoryboard
from backend.modules.video_storyboards.layout import public_payload

#: A generation runs for at most 45 minutes (the actor's time limit), so a row
#: still pending an hour after its last claim has no live worker.
STALE_PENDING_AFTER = timedelta(hours=1)
#: A failed generation is retried by the next request after this long, until
#: ``MAX_ATTEMPTS`` have failed. A source that is not a decodable video is
#: recorded at ``MAX_ATTEMPTS`` at once.
RETRY_FAILED_AFTER = timedelta(hours=1)
MAX_ATTEMPTS = 3

_TABLE: Table = VideoStoryboard.__table__  # type: ignore[attr-defined]


class StaleGeneration(Exception):
    """A newer generation owns the row; this worker's output must be discarded."""


def storyboard_key(
    project_id: uuid.UUID, file_id: uuid.UUID, source_key: str, token: uuid.UUID
) -> str:
    """The packed blob's key, unique to one source blob and one generation.

    Including the generation token keeps two generations of the same source
    from ever writing the same object, so discarding a stale generation's blob
    cannot delete the one a newer generation committed.
    """
    digest = hashlib.sha256(f"{source_key}\n{token}".encode()).hexdigest()[:16]
    return f"files/{project_id}/{file_id}.storyboard.{digest}.bin"


def current_storyboard(session: Session, file_asset: FileAsset) -> VideoStoryboard | None:
    """The storyboard of the file's current blob, if one was ever requested."""
    return session.execute(
        select(VideoStoryboard).where(
            col(VideoStoryboard.file_id) == file_asset.id,
            col(VideoStoryboard.source_key) == file_asset.blob_key,
        )
    ).scalar_one_or_none()


def request_storyboard(
    session: Session, file_asset: FileAsset
) -> tuple[dict[str, Any], tuple[uuid.UUID, uuid.UUID] | None]:
    """The response payload, and ``(storyboard id, token)`` to queue after commit.

    Creates the row on first request, and reclaims a pending row abandoned by
    its worker or a failed row due for another attempt. The caller commits
    before sending, so the worker always finds the row it is given.
    """
    row = current_storyboard(session, file_asset)
    if row is None:
        token = uuid.uuid4()
        created = session.execute(
            insert(_TABLE)
            .values(
                id=uuid.uuid4(),
                tenant_id=file_asset.tenant_id,
                project_id=file_asset.project_id,
                file_id=file_asset.id,
                source_key=file_asset.blob_key,
                status="pending",
                generation_token=token,
            )
            .on_conflict_do_nothing(constraint="uq_video_storyboards_file_source")
            .returning(_TABLE.c.id)
        ).scalar_one_or_none()
        if created is not None:
            return {"status": "pending"}, (created, token)
        row = current_storyboard(session, file_asset)
        if row is None:
            raise RuntimeError("storyboard row vanished after a conflicting insert")
    if row.status == "ready":
        return public_payload(row.manifest or {}), None
    if row.status == "pending":
        return {"status": "pending"}, _requeue(session, row.id, "pending", STALE_PENDING_AFTER)
    if row.attempts < MAX_ATTEMPTS:
        requeued = _requeue(session, row.id, "failed", RETRY_FAILED_AFTER)
        if requeued is not None:
            return {"status": "pending"}, requeued
    return {"status": "unavailable"}, None


def _requeue(
    session: Session, storyboard_id: uuid.UUID, status: str, idle: timedelta
) -> tuple[uuid.UUID, uuid.UUID] | None:
    token = uuid.uuid4()
    claimed = session.execute(
        update(_TABLE)
        .where(
            _TABLE.c.id == storyboard_id,
            _TABLE.c.status == status,
            _TABLE.c.updated_at < func.now() - idle,
        )
        .values(status="pending", generation_token=token, updated_at=func.now())
        .returning(_TABLE.c.id)
    ).scalar_one_or_none()
    return (claimed, token) if claimed is not None else None


def claim_generation(
    session: Session, storyboard_id: uuid.UUID, token: uuid.UUID
) -> VideoStoryboard | None:
    """Mark the generation started; ``None`` when a newer one owns the row."""
    claimed = session.execute(
        update(_TABLE)
        .where(_owned(storyboard_id, token))
        .values(updated_at=func.now())
        .returning(_TABLE.c.id)
    ).scalar_one_or_none()
    if claimed is None:
        return None
    return session.get(VideoStoryboard, claimed, populate_existing=True)


def complete_generation(
    session: Session,
    storyboard_id: uuid.UUID,
    token: uuid.UUID,
    *,
    blob_key: str,
    manifest: dict[str, Any],
) -> list[str]:
    """Publish the storyboard; return the packed blobs of superseded sources.

    Rows for the file's earlier blobs are deleted in the same transaction. Their
    blobs are returned rather than deleted so the caller removes them only
    after this commit succeeds.
    """
    finished = session.execute(
        update(_TABLE)
        .where(_owned(storyboard_id, token))
        .values(status="ready", blob_key=blob_key, manifest=manifest, updated_at=func.now())
        .returning(_TABLE.c.file_id, _TABLE.c.source_key)
    ).one_or_none()
    if finished is None:
        raise StaleGeneration(str(storyboard_id))
    superseded = session.execute(
        delete(_TABLE)
        .where(_TABLE.c.file_id == finished.file_id, _TABLE.c.source_key != finished.source_key)
        .returning(_TABLE.c.blob_key)
    ).scalars()
    return [key for key in superseded if key]


def fail_generation(
    session: Session, storyboard_id: uuid.UUID, token: uuid.UUID, *, permanent: bool
) -> None:
    """Record a failed attempt; a permanent failure is never retried."""
    attempts = _TABLE.c.attempts + 1
    session.execute(
        update(_TABLE)
        .where(_owned(storyboard_id, token))
        .values(
            status="failed",
            attempts=func.greatest(attempts, MAX_ATTEMPTS) if permanent else attempts,
            updated_at=func.now(),
        )
    )


def branch_file_storyboard_keys(session: Session, branch_id: uuid.UUID) -> set[str]:
    """Packed storyboard blobs of the files a project branch owns.

    Storyboard rows carry no branch of their own; they follow their file and
    are removed with it by the foreign key, so their blobs are purged with the
    branch's files.
    """
    files: Table = FileAsset.__table__  # type: ignore[attr-defined]
    keys = session.execute(
        select(_TABLE.c.blob_key)
        .select_from(_TABLE.join(files, files.c.id == _TABLE.c.file_id))
        .where(files.c.project_branch_id == branch_id, _TABLE.c.blob_key.is_not(None))
    ).scalars()
    return {key for key in keys if key}


def _owned(storyboard_id: uuid.UUID, token: uuid.UUID) -> ColumnElement[bool]:
    """The row while this generation still owns it."""
    return and_(
        _TABLE.c.id == storyboard_id,
        _TABLE.c.generation_token == token,
        _TABLE.c.status == "pending",
    )


__all__ = [
    "MAX_ATTEMPTS",
    "RETRY_FAILED_AFTER",
    "STALE_PENDING_AFTER",
    "StaleGeneration",
    "branch_file_storyboard_keys",
    "claim_generation",
    "complete_generation",
    "current_storyboard",
    "fail_generation",
    "request_storyboard",
    "storyboard_key",
]
