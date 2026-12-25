"""One run at a time writes a transform's output."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.db.lock_contention import is_lock_contention
from backend.core.transforms.errors import TransformExecutionError

BUSY_MESSAGE = (
    "Another run of this transform is still writing its output. "
    "Run it again once that run finishes."
)


def hold_transform_write(session: Session, transform_id: uuid.UUID) -> None:
    """Wait for any other run of this transform, then hold it until this transaction ends.

    Pipelines, the scheduler, the API and agents can all run one transform.
    Two runs rewriting its output together leave the later one updating a row
    the first replaced. The lock is released when the caller commits the
    output. A wait past the session's lock timeout raises a transform error
    whose cause is the lock contention, so a pipeline step waits and retries.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    try:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"transform_write:{transform_id}"},
        )
    except OperationalError as exc:
        if is_lock_contention(exc):
            raise TransformExecutionError(BUSY_MESSAGE) from exc
        raise
