"""Durable, fenced handoff when a worker process is interrupted."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any, cast

from sqlalchemy import func, update
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

from backend.core.runtime.contract import FAILURE_INTERRUPTED, RunKind, run_column
from backend.core.runtime.lease import RunLeaseLost

logger = logging.getLogger(__name__)


def handoff_interrupted_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
) -> None:
    """Return an interrupted owned attempt to the durable queue, fenced.

    The caller uses a transaction separate from the interrupted work. Earlier
    phase checkpoints remain durable, while unfinished work rolls back. The
    token-clear makes the handoff and attempt refund exactly once.
    """

    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, "lease_token") == lease_token)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.claimed))
            .values(
                **{
                    kind.status_field: kind.statuses.queued[0],
                    "lease_token": None,
                    "lease_expires_at": None,
                    "attempt_count": func.greatest(run_column(kind, "attempt_count"), 1) - 1,
                    "dispatch_expires_at": None,
                    "blocked_reason": None,
                    "failure_kind": FAILURE_INTERRUPTED,
                }
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    if not result.rowcount:
        raise RunLeaseLost(f"{kind.name} run {run_id} lease was superseded")


def interruption_handoff_recorder(
    session_factory: Callable[[], AbstractContextManager[Session]],
    kind: RunKind,
    *,
    label: str,
) -> Callable[..., None]:
    """Build a ``guard_run`` interruption recorder that hands the run back.

    The recorder commits the handoff in its own session. A superseded lease
    means another owner already moved on; any other failure leaves lease
    expiry as the recovery path. Neither may mask the worker's shutdown.
    """

    def record_interruption(
        *,
        run_id: uuid.UUID,
        lease_token: uuid.UUID,
        message: str,
        failure_kind: str | None = None,
    ) -> None:
        del message, failure_kind
        try:
            with session_factory() as session:
                handoff_interrupted_run(session, kind, run_id, lease_token=lease_token)
                session.commit()
        except RunLeaseLost:
            logger.warning("%s %s: interruption handoff lost its lease", label, run_id)
        except Exception:  # noqa: BLE001 - lease expiry remains the recovery fallback
            logger.exception(
                "%s %s: interruption handoff failed; lease recovery remains active",
                label,
                run_id,
            )

    return record_interruption


__all__ = ["handoff_interrupted_run", "interruption_handoff_recorder"]
