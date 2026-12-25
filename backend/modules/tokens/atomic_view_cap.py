"""Atomic view-count + cap enforcement for capability tokens.

A security pass caught the SELECT-then-UPDATE race in
the original embed-token redeem path: concurrent redeems of a
near-cap token could ALL pass the in-Python ``view_count >=
max_views`` check simultaneously before any of them flushed
the increment, silently overshooting the cap. The fix is to
issue a single SQL ``UPDATE ... SET view_count = view_count + 1
WHERE view_count < max_views`` and check the rowcount: zero
means the cap won the race.

Share links hit the same shape. Centralising the
primitive here means a future capability-token surface shares
the same race-free pattern — and a fix to the SQL or the
locking semantics lands once.

The function takes the SQLAlchemy model class + the row id and
the max_views value; it doesn't touch the rest of the redeem
flow (token verify, expiry, revocation) which stays in each
consumer's service module so per-feature error classes and
extra checks can layer on top.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import update
from sqlmodel import Session, col


def bump_view_count_atomically(
    session: Session,
    *,
    model: type[Any],
    row_id: uuid.UUID,
    max_views: int | None,
) -> bool:
    """Atomically bump ``view_count`` on the row, optionally
    enforcing ``view_count < max_views`` in the same statement.

    Returns ``True`` when the increment landed, ``False`` when
    the cap won the race (caller maps to a redeem-error).

    The model class MUST have ``id`` and ``view_count`` columns
    (both name + Python attribute). The caller supplies the row
    id rather than the loaded ORM instance so the UPDATE is the
    single source of truth — a stale in-Python ``view_count``
    on the loaded row can't influence the gate."""
    stmt = update(model).where(col(model.id) == row_id).values(view_count=model.view_count + 1)
    if max_views is not None:
        stmt = stmt.where(col(model.view_count) < max_views)
    result = session.execute(stmt)
    # SQLAlchemy 2.x CursorResult.rowcount is well-defined for
    # UPDATE/DELETE; mypy stub gap requires the attr-ignore.
    return (result.rowcount or 0) > 0  # type: ignore[attr-defined]


__all__ = ["bump_view_count_atomically"]
