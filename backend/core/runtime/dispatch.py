"""Durable broker-offer reservations, separate from execution ownership."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import ColumnElement, true, update
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.core.runtime.contract import BLOCKED_REASON_MAX_LENGTH, RunKind, run_column
from backend.models.base import utcnow


def requeue_and_reserve_dispatch(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID | None,
) -> bool:
    """Fence one expired execution and reserve its next broker offer."""

    now = utcnow()
    token = run_column(kind, "lease_token")
    token_matches = token.is_(None) if lease_token is None else token == lease_token
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(token_matches)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.claimed))
            .where(
                run_column(kind, "lease_expires_at").is_(None)
                | (run_column(kind, "lease_expires_at") < now - kind.reclaim_grace)
            )
            .values(
                **{
                    kind.status_field: kind.statuses.queued[0],
                    "lease_token": None,
                    "lease_expires_at": None,
                    "last_dispatched_at": now,
                    "dispatch_expires_at": now + kind.dispatch_ttl,
                    "dispatch_count": run_column(kind, "dispatch_count") + 1,
                    "blocked_reason": None,
                }
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    return bool(result.rowcount)


def reserve_dispatch(session: Session, kind: RunKind, run_id: uuid.UUID) -> bool:
    """Reserve one broker offer without claiming execution ownership."""

    now = utcnow()
    expires = run_column(kind, "dispatch_expires_at")
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.queued))
            .where(run_column(kind, "lease_token").is_(None))
            .where(expires.is_(None) | (expires < now))
            .values(
                last_dispatched_at=now,
                dispatch_expires_at=now + kind.dispatch_ttl,
                dispatch_count=run_column(kind, "dispatch_count") + 1,
                blocked_reason=None,
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    return bool(result.rowcount)


def defer_blocked_dispatch(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    blocker: str,
) -> bool:
    """Defer an expired queued reservation while admission blocks the run."""

    now = utcnow()
    expires = run_column(kind, "dispatch_expires_at")
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.queued))
            .where(run_column(kind, "lease_token").is_(None))
            .where(expires.is_(None) | (expires < now))
            .values(
                dispatch_expires_at=now + kind.dispatch_ttl,
                blocked_reason=blocker[:BLOCKED_REASON_MAX_LENGTH],
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    return bool(result.rowcount)


def renew_dispatch(session: Session, kind: RunKind, run_id: uuid.UUID) -> bool:
    """Reserve the next broker offer for a queued run whose delivery passed it over.

    Unlike :func:`reserve_dispatch` this renews a reservation that is still
    live: the delivery that held it was just consumed, and the caller sends the
    next offer itself once this commits, so recovery must not send a second.
    The run now waits for that offer, not on an earlier admission refusal, so
    its ``blocked_reason`` is cleared.
    """

    now = utcnow()
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.queued))
            .where(run_column(kind, "lease_token").is_(None))
            .values(
                last_dispatched_at=now,
                dispatch_expires_at=now + kind.dispatch_ttl,
                dispatch_count=run_column(kind, "dispatch_count") + 1,
                blocked_reason=None,
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    return bool(result.rowcount)


def offer_not_deferred(kind: RunKind, now: datetime) -> ColumnElement[bool]:
    """True for runs whose kind has no offer backoff or whose backoff has ended.

    Recovery offers a queued run, and a fair turn counts it as deliverable,
    only once this holds (``RunKind.dispatch_not_before_field``).
    """

    if kind.dispatch_not_before_field is None:
        return true()
    not_before = run_column(kind, kind.dispatch_not_before_field)
    return not_before.is_(None) | (not_before <= now)


__all__ = [
    "defer_blocked_dispatch",
    "offer_not_deferred",
    "renew_dispatch",
    "requeue_and_reserve_dispatch",
    "reserve_dispatch",
]
