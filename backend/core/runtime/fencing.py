"""Commit-boundary fencing for durable run output transactions."""

from __future__ import annotations

import uuid

from sqlmodel import Session, select

from backend.core.runtime.contract import RunKind, run_column
from backend.core.runtime.lease import RunLeaseLost


def lock_run_for_commit(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    """Linearize a work transaction's commit against lease revocation.

    A checkpoint immediately before commit leaves a race where recovery can
    replace the token before output writes land. Locking the run row with the
    token predicate makes either revocation or the output transaction win
    first, and the loser observes that ordering before it writes.

    NO KEY UPDATE still excludes lease/status updates and other fences, while
    allowing independent child-ledger foreign keys to take KEY SHARE. Run ids
    are immutable; excluding those references would add no ownership protection.

    Acquire this lock only at the commit boundary. Holding it during work
    would block the independent heartbeat connection.
    """

    row = session.execute(
        select(run_column(kind, "id"))
        .where(run_column(kind, "id") == run_id)
        .where(run_column(kind, "lease_token") == lease_token)
        .where(run_column(kind, kind.status_field).in_(kind.statuses.claimed))
        .with_for_update(key_share=True),
        execution_options={"synchronize_session": False},
    ).first()
    if row is None:
        raise RunLeaseLost(f"{kind.name} run {run_id} lease was superseded")


__all__ = ["lock_run_for_commit"]
