"""Wake the asset-graph worker lane once queued work is durably committed.

``enqueue_asset_execution`` only writes a QUEUED row. Nothing reads that row
until a drain runs, and the worker fleet that owns the ``asset_graph`` queue
scales from zero on broker messages alone, so a row with no message waits for
the scheduler's periodic tick -- or forever, when that tick is not running.
``enqueue_asset_execution`` therefore schedules one drain message per branch and delay,
sent only after the enqueuing transaction commits so the worker cannot wake
before the row it should pick up exists; a rollback discards it.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope

logger = logging.getLogger(__name__)

_DRAIN_AFTER_COMMIT_KEY = "asset_graph_drain_branches"
_SAVEPOINTS_KEY = "asset_graph_drain_savepoints"


@dataclass
class _CommitIntents:
    drains: set[tuple[uuid.UUID | None, int]] = field(default_factory=set)
    retry_times: dict[uuid.UUID, datetime] = field(default_factory=dict)

    def snapshot(self) -> _CommitIntents:
        return _CommitIntents(self.drains.copy(), self.retry_times.copy())


def _intents(session: OrmSession) -> _CommitIntents:
    return session.info.setdefault(_DRAIN_AFTER_COMMIT_KEY, _CommitIntents())


def remember_pending_retry_time(
    session: Session, execution_id: uuid.UUID, not_before: datetime
) -> None:
    _intents(session).retry_times[execution_id] = not_before


def take_pending_retry_time(session: Session, execution_id: uuid.UUID) -> datetime | None:
    return _intents(session).retry_times.pop(execution_id, None)


_CURRENT_BRANCH = object()


def schedule_asset_graph_drain_after_commit(
    session: Session,
    *,
    branch_id: uuid.UUID | None | object = _CURRENT_BRANCH,
    delay_ms: int = 0,
) -> None:
    """Record that a branch needs an asset-graph drain once this session commits.

    Defaults to the selected branch; pass ``branch_id`` when the queued row
    belongs to another branch than the caller is scoped to.
    Immediate and delayed wakes are retained independently.
    """
    if delay_ms < 0:
        raise ValueError("Asset-graph drain delay must not be negative")
    pending = _intents(session).drains
    if branch_id is _CURRENT_BRANCH:
        pending.add((current_project_branch_id(), delay_ms))
    else:
        pending.add((branch_id, delay_ms))  # type: ignore[arg-type]


@event.listens_for(OrmSession, "after_commit")
def _dispatch_scheduled_asset_graph_drains(session: OrmSession) -> None:
    if session.in_nested_transaction():
        return
    intents = session.info.pop(_DRAIN_AFTER_COMMIT_KEY, None)
    if intents is None or not intents.drains:
        return
    try:
        from backend.workers.asset_graph import enqueue_asset_graph_drain
    except Exception:
        logger.exception("Failed to import committed asset-graph dispatcher")
        return
    for branch_id, delay_ms in intents.drains:
        try:
            with selected_branch_scope(branch_id):
                if delay_ms:
                    enqueue_asset_graph_drain(delay_ms=delay_ms)
                else:
                    enqueue_asset_graph_drain()
        except Exception:
            logger.exception("Failed to enqueue committed asset-graph work")


@event.listens_for(OrmSession, "after_rollback")
def _discard_rolled_back_asset_graph_drains(session: OrmSession) -> None:
    nested = session.get_nested_transaction()
    if nested is None:
        session.info.pop(_DRAIN_AFTER_COMMIT_KEY, None)
        return
    previous = session.info.get(_SAVEPOINTS_KEY, {}).get(nested)
    if previous is None:
        session.info.pop(_DRAIN_AFTER_COMMIT_KEY, None)
    else:
        session.info[_DRAIN_AFTER_COMMIT_KEY] = previous.snapshot()


@event.listens_for(OrmSession, "after_transaction_create")
def _remember_savepoint_intents(session: OrmSession, transaction: SessionTransaction) -> None:
    if transaction.nested:
        current = session.info.get(_DRAIN_AFTER_COMMIT_KEY)
        session.info.setdefault(_SAVEPOINTS_KEY, {})[transaction] = (
            current.snapshot() if current else None
        )


@event.listens_for(OrmSession, "after_transaction_end")
def _release_transaction_intents(session: OrmSession, transaction: SessionTransaction) -> None:
    if transaction.parent is None:
        session.info.pop(_DRAIN_AFTER_COMMIT_KEY, None)
        session.info.pop(_SAVEPOINTS_KEY, None)
    else:
        session.info.get(_SAVEPOINTS_KEY, {}).pop(transaction, None)
