"""Interrupt function execution when an operation's cancellation is recorded."""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import contextmanager
from contextvars import copy_context

from sqlmodel import col, select

from backend.core.db.session import get_session
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution

logger = logging.getLogger(__name__)


@contextmanager
def watch_operation_cancellation(run_id: uuid.UUID):
    cancelled = threading.Event()
    stopped = threading.Event()
    context = copy_context()

    def watch() -> None:
        while not stopped.is_set():
            try:
                with get_session() as session:
                    requested = session.exec(
                        select(OntologyOperationExecution.cancel_requested_at).where(
                            col(OntologyOperationExecution.operation_run_id) == run_id
                        )
                    ).first()
                if requested is not None:
                    cancelled.set()
                    return
            except Exception:
                logger.exception("Cannot check operation function cancellation for %s", run_id)
                cancelled.set()
                return
            stopped.wait(0.25)

    thread = threading.Thread(target=context.run, args=(watch,), daemon=True)
    thread.start()
    try:
        yield cancelled
    finally:
        stopped.set()
        thread.join(timeout=2)
