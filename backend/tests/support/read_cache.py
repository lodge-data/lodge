"""Helpers for tests of the entity response cache.

The test session runs every statement of a test in one transaction, and the data
version log keeps one row per project and transaction. ``commit_boundary`` makes
the writes made so far look like those of an earlier, committed transaction: the
next write adds a row of its own, and the session no longer counts as having
written, which is the position of a request that reads data another request
committed.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.database_roles import owner_role


def commit_boundary(session: Session) -> None:
    session.execute(
        text(
            "UPDATE read_cache_changes SET xact_id = -id "
            "WHERE xact_id = (pg_current_xact_id()::text)::bigint"
        )
    )


def public_app_commit_boundary(session: Session) -> None:
    """``commit_boundary`` for the hosted-app read journal (owner-only, migration 0907)."""

    with owner_role(session):
        session.execute(
            text(
                "UPDATE lodge_private.read_input_changes SET xact_id = -id "
                "WHERE xact_id = (pg_current_xact_id()::text)::bigint"
            )
        )


__all__ = ["commit_boundary", "public_app_commit_boundary"]
