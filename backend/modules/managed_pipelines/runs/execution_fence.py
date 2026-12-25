"""Keep one queued pipeline executor exclusive across its internal commits."""

from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime

from sqlalchemy import Connection, Engine, event, text
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session, select

from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode

logger = logging.getLogger(__name__)
_LOCK = "pipeline_execution_lock"


def holds_execution_lock(session: Session, run_id: uuid.UUID) -> bool:
    held = session.info.get(_LOCK)
    return bool(
        held and held[0] == run_id and session.connection().connection.dbapi_connection is held[1]
    )


@contextmanager
def pipeline_execution_lock(session: Session, run_id: uuid.UUID) -> Iterator[bool]:
    """Pin the work connection; a transaction commit must not release exclusivity.

    No extra checkout is retained: this connection also executes all node work.
    A replacement connection cannot continue after losing the server-side lock.
    """
    original_bind = session.get_bind()
    binding = (
        original_bind.connect() if isinstance(original_bind, Engine) else nullcontext(original_bind)
    )
    with binding as connection:
        session.bind = connection
        original_driver = connection.connection.dbapi_connection
        acquired = False

        def check_connection(
            session: Session, transaction: SessionTransaction, connection: Connection
        ) -> None:
            del session, transaction
            if connection.connection.dbapi_connection is not original_driver:
                raise RuntimeError("Pipeline execution connection was lost")

        try:
            acquired = bool(
                session.scalar(
                    text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"),
                    {"key": f"managed_pipeline_execution:{run_id}"},
                )
            )
            if acquired:
                session.info[_LOCK] = (run_id, original_driver)
                event.listen(session, "after_begin", check_connection)
            yield acquired
        finally:
            unwinding = sys.exception() is not None
            session.info.pop(_LOCK, None)
            if acquired:
                event.remove(session, "after_begin", check_connection)
            try:
                session.rollback()
                if acquired and not connection.invalidated:
                    if connection.connection.dbapi_connection is not original_driver:
                        connection.invalidate()
                    else:
                        connection.execute(
                            text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"),
                            {"key": f"managed_pipeline_execution:{run_id}"},
                        )
                        connection.rollback()
            except Exception:
                connection.invalidate()
                if not unwinding:
                    raise
                logger.exception("Discarding pipeline connection after lock cleanup failed")
            finally:
                session.bind = original_bind


def recover_interrupted_transform_nodes(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    max_attempts: int,
    now: datetime,
) -> None:
    """A new exclusive executor may resume transforms left by a departed one.

    A departed executor stopped through no fault of the step (a deploy, or
    project access updating; it left a marker, see ``runs/handoff.py``) is not
    charged the attempt.
    """
    from backend.modules.managed_pipelines.runs import handoff, state

    if not holds_execution_lock(session, run.id):
        return
    interrupted = [node for node in run_nodes.values() if handoff.is_inline_in_flight(node)]
    if not interrupted:
        return
    handoff_reason = handoff.consume_handoff_marker(session, run.id)
    for node in interrupted:
        if handoff_reason is not None:
            handoff.requeue_interrupted_node(node, handoff_reason)
            session.add(node)
            continue
        previous_counts = dict(node.counts or {})
        message = "Previous transform execution stopped before reporting completion"
        if node.attempt_count < max_attempts:
            state.reset_node_for_retry(node, message=message)
        else:
            state.mark_node_failed(
                node, now=now, message=message, kind="InterruptedTransformExecution"
            )
        node.error_samples[-1] = {**node.error_samples[-1], "previous_counts": previous_counts}
        session.add(node)


def recover_contended_transform_nodes(session: Session, run_id: uuid.UUID, exc: Exception) -> None:
    """Preserve a retry when inline progress committed before a database abort."""
    from backend.core.db.lock_contention import is_lock_contention
    from backend.modules.managed_pipelines.runs import state

    if not is_lock_contention(exc):
        return
    session.rollback()
    if not holds_execution_lock(session, run_id):
        return
    run = session.get(ManagedPipelineRun, run_id)
    if run is None or run.status in state.TERMINAL_RUN_STATUSES:
        return
    nodes = session.exec(
        select(ManagedPipelineRunNode).where(
            ManagedPipelineRunNode.run_id == run_id,
            ManagedPipelineRunNode.node_type == "transform_run",
            ManagedPipelineRunNode.status == "running",
        )
    ).all()
    for node in nodes:
        if (node.counts or {}).get("phase") != "executing":
            continue
        previous_counts = dict(node.counts)
        state.reset_node_for_retry(node, message="Database lock contention; retrying transform")
        node.error_samples[-1] = {
            **node.error_samples[-1],
            "kind": "LockContention",
            "previous_counts": previous_counts,
        }
        session.add(node)
    session.commit()
