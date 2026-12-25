"""Hand a resumable asset-graph execution back to the queue at worker shutdown.

A deploy restarts the worker. The deployer waits for leased work, but only up
to the resumable ceiling for work whose lease says ``resume=handoff``; past it
the worker is stopped through the lease (``scripts/lib/deploy-drain.sh``). On
Oct 29 2026 card rebuilds came due back to back, each taking a fresh lease
without that mark, so the worker stayed on the old release for over an hour.

An execution of resumable assets (``AssetDefinition.resumable``) now asks to
be interrupted when the worker shuts down. The interruption rolls back only
the unit in flight; the execution row returns to ``queued`` with its attempt
refunded, a fresh drain message is offered, and the next worker, on the new
release, continues without redoing the committed units.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, cast

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlmodel import Session, col

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph.core.registry import AssetNotFoundError, get_asset
from backend.modules.asset_graph.core.types import AssetKey

logger = logging.getLogger(__name__)

HANDOFF_MESSAGE = "worker restarted for a deploy; resuming from completed work"


def assets_resumable(asset_key: AssetKey, *, include_upstream: bool) -> bool:
    """Whether every asset the execution computes declares itself resumable."""

    pending = [asset_key]
    seen: set[AssetKey] = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        try:
            definition = get_asset(key)
        except AssetNotFoundError:
            return False
        if not definition.resumable:
            return False
        if include_upstream:
            pending.extend(definition.deps)
    return True


def hand_back(session: Session, row_id: uuid.UUID, *, attempts: int) -> bool:
    """Return the interrupted attempt to ``queued``, fenced on that attempt.

    Returns False when the row moved on (cancelled, finished, or claimed by a
    newer attempt), which leaves it alone.
    """

    from backend.modules.asset_graph.dispatch.drain_after_commit import (
        schedule_asset_graph_drain_after_commit,
    )

    now = datetime.now(timezone.utc)
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(AssetGraphExecution)
            .where(col(AssetGraphExecution.id) == row_id)
            .where(col(AssetGraphExecution.status) == AssetGraphExecutionStatus.RUNNING)
            .where(col(AssetGraphExecution.attempts) == attempts)
            .where(col(AssetGraphExecution.cancel_requested_at).is_(None))
            .values(
                status=AssetGraphExecutionStatus.QUEUED,
                attempts=max(0, attempts - 1),
                next_attempt_at=now,
                last_finished_at=now,
                last_error=HANDOFF_MESSAGE,
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    if not result.rowcount:
        return False
    # The drain message is offered once the handoff commits; the next worker
    # consumes it.
    schedule_asset_graph_drain_after_commit(session)
    return True


@contextmanager
def handoff_on_shutdown(
    session: Session, row: AssetGraphExecution, *, resumable: bool
) -> Iterator[None]:
    """Run a resumable execution so a worker shutdown hands it back.

    A non-resumable execution runs exactly as before: the shutdown grace lets
    it finish, or lease expiry and stale-running recovery re-queue it.
    """

    if not resumable:
        yield
        return

    from dramatiq.middleware import Shutdown

    from backend.workers.runtime import interrupt_on_worker_shutdown

    row_id, attempts = row.id, row.attempts
    try:
        with interrupt_on_worker_shutdown():
            yield
    except Shutdown:
        logger.warning("asset-graph execution %s interrupted by shutdown; handing back", row_id)
        try:
            session.rollback()
            if hand_back(session, row_id, attempts=attempts):
                session.commit()
            else:
                session.rollback()
        except Exception:  # noqa: BLE001 - stale-running recovery re-queues it
            logger.exception("asset-graph execution %s handoff failed", row_id)
        raise


__all__ = ["HANDOFF_MESSAGE", "assets_resumable", "handoff_on_shutdown"]
