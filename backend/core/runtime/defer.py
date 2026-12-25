"""Yield a fenced attempt while an external service finishes its work."""

import uuid

from sqlalchemy import func
from sqlmodel import Session

from backend.core.runtime.contract import RunKind, run_column
from backend.core.runtime.lease import fenced_update


def defer_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    values: dict | None = None,
) -> None:
    """Release only this attempt and preserve its durable phase checkpoint.

    Waiting for a remote scan is successful work, not another failed attempt.
    The absolute deadline remains unchanged; recovery owns any lost next offer.
    """
    fenced_update(
        session,
        kind,
        run_id,
        lease_token,
        {
            **(values or {}),
            kind.status_field: kind.statuses.queued[0],
            "lease_token": None,
            "lease_expires_at": None,
            "dispatch_expires_at": None,
            "attempt_count": func.greatest(run_column(kind, "attempt_count"), 1) - 1,
        },
    )


def requeue_attempt(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    values: dict | None = None,
) -> None:
    """Hand a failed attempt back to the queue without refunding it.

    Unlike :func:`defer_run`, the attempt still counts: a retry after a
    passing outage stays inside ``max_attempts``, and the claim that picks it
    up enforces that cap and the unchanged absolute deadline.
    """
    fenced_update(
        session,
        kind,
        run_id,
        lease_token,
        {
            **(values or {}),
            kind.status_field: kind.statuses.queued[0],
            "lease_token": None,
            "lease_expires_at": None,
            "dispatch_expires_at": None,
            "blocked_reason": None,
        },
    )
