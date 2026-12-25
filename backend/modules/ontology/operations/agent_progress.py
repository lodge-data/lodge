"""Operator-readable progress for an operation backed by an agent task.

Reuses ``operation_progress`` rather than adding a second progress table: a
worker-backed job in this codebase already reports there, and an operator
looking for "what is this thing doing" should not have to know which kind of
job they are looking at.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.operation_progress import OperationProgress
from backend.modules.ontology.operations.progress import record_operation_progress


def record_operation_agent_progress(
    session: Session,
    *,
    run: OntologyOperationRun,
    counts: dict[str, Any] | None = None,
    stage: str | None = None,
    detail: str | None = None,
    status: str | None = None,
) -> OperationProgress:
    """Upsert the progress row for this operation run."""
    from backend.modules.ontology.operations.agent_adapter import (
        OPERATION_AGENT_PROGRESS_KIND,
    )

    return record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_AGENT_PROGRESS_KIND,
        counts=counts,
        stage=stage,
        detail=detail,
        status=status,
    )


__all__ = ["record_operation_agent_progress"]
