"""Attribute metered usage to the managed-pipeline run whose work spent it.

A pipeline run executes as many queue messages: its own advance messages and
every job they enqueue (connector syncs, materializations, model calls). The
worker middleware sets the run for the duration of each such message, and
``reserve`` writes it into every admission made meanwhile, so the ledger can
answer what one run cost (``details->>'pipeline_run_id'``).
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar

#: Queue message option and admission ``details`` key carrying the run id.
PIPELINE_RUN_KEY = "pipeline_run_id"

_CURRENT_RUN: ContextVar[uuid.UUID | None] = ContextVar("metered_pipeline_run_id", default=None)


def current_pipeline_run_id() -> uuid.UUID | None:
    """The run whose work is executing in this context, or None."""
    return _CURRENT_RUN.get()


def set_current_pipeline_run_id(run_id: uuid.UUID | None) -> None:
    """Pin (or clear) the run for the rest of this worker message."""
    _CURRENT_RUN.set(run_id)


def parse_pipeline_run_id(raw: object) -> uuid.UUID | None:
    """A run id read from a queue message option. A malformed value is no run."""
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def attribution_details() -> dict[str, str]:
    """Admission ``details`` naming the current run, empty outside a run."""
    run_id = _CURRENT_RUN.get()
    return {PIPELINE_RUN_KEY: str(run_id)} if run_id is not None else {}
