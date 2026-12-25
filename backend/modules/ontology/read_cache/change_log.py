"""Keep the data-version log short without ever repeating a version.

A project's version is ``(max(id), count(*))`` over its ``read_cache_changes``
rows, so the version query reads every row the project holds. Compaction replaces
a busy project's committed rows with one new row. The new row has the highest id
the project has ever had, so the version after compaction differs from every
version before it: compaction can cost a cached response its validity, never
make a stale one valid.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

_COMPACT = text(
    """
    WITH busy AS (
        SELECT project_id, max(id) AS top
        FROM read_cache_changes
        GROUP BY project_id
        HAVING count(*) > :threshold
    ),
    removed AS (
        DELETE FROM read_cache_changes log
        USING busy
        WHERE log.project_id = busy.project_id AND log.id <= busy.top
        RETURNING log.project_id
    )
    INSERT INTO read_cache_changes (project_id)
    SELECT DISTINCT project_id FROM removed
    """
)


def compact_change_log(session: Session, *, threshold: int) -> int:
    """Replace the rows of every project holding more than ``threshold``; returns projects."""

    # One compactor at a time: a second would find nothing to remove, but two
    # racing deletes of the same rows would each insert a replacement.
    if not session.execute(
        text(
            "SELECT pg_try_advisory_xact_lock(hashtextextended('read_cache_changes_compaction', 0))"
        )
    ).scalar_one():
        return 0
    result = session.execute(_COMPACT, {"threshold": threshold})
    session.commit()
    return int(cast(CursorResult[Any], result).rowcount or 0)


__all__ = ["compact_change_log"]
