"""Serialize publication across expired and successor summary worker leases."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session


@contextmanager
def publication_guard(session: Session, shape_id: str) -> Iterator[bool]:
    """Hold a database lock through both the durable snapshot and Redis writes.

    Redis ownership can expire while a process is paused after checking it.
    The independent database connection prevents its successor publishing until
    the older publisher has finished or disconnected.
    """
    key = f"ontology-summary-publication:{shape_id}"
    engine = session.get_bind().engine
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        try:
            acquired = bool(
                conn.execute(
                    text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), {"key": key}
                ).scalar_one()
            )
        except BaseException:
            # The server may have acquired the lock before the reply was lost.
            conn.invalidate()
            raise
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    if not conn.execute(
                        text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": key}
                    ).scalar_one():
                        raise RuntimeError("Summary publication lock was lost")
                except BaseException:
                    # A pooled connection must never retain a session-level lock.
                    conn.invalidate()
                    raise
