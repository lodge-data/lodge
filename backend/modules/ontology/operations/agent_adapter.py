"""Backing an operation with an agent task.

The judgment half of operational work: research this prospect, draft this
message, decide whether this reads as ready. A pipeline runs an agent over
rows and gets data; an operation runs one over a single object and gets an
effect.

Worker-backed, because an agent task takes minutes and an operator should not
be holding a request open while it thinks. ``executing`` was already in the
run's status vocabulary, so the handoff needs no new state.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.errors import OperationValidationError

#: Progress rows are keyed by kind + id; this is the kind an operation-backed
#: agent task reports under.
OPERATION_AGENT_PROGRESS_KIND = "ontology_operation_agent_task"


@dataclass
class OperationRunSink:
    """The sink an operation provides to an agent task.

    Mirrors ``PipelineNodeSink``. The two differ only in what they are
    reporting to; the runtime that executes agents does not know or care which
    it has, which is the point of naming the seam.
    """

    run: OntologyOperationRun

    @property
    def correlation_id(self) -> uuid.UUID:
        return self.run.id

    @property
    def run_id(self) -> uuid.UUID:
        return self.run.id

    @property
    def node_key(self) -> str:
        return f"operation:{self.run.operation_type_id}"

    def record_counts(self, session: Session, **counts: Any) -> None:
        """Surface progress an operator can read while the agent works."""
        from backend.modules.ontology.operations.agent_progress import (
            record_operation_agent_progress,
        )

        record_operation_agent_progress(session, run=self.run, counts=counts)

    def is_cancel_requested(self) -> bool:
        """Whether an operator asked this run to stop.

        Polled between agent continuations. ``cancel_operation_run`` records
        the request rather than flipping the status precisely so this can
        observe it and stop between steps instead of being killed mid-write.
        """
        return self.run.cancel_requested_at is not None


def enqueue_agent_task_adapter(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Hand the run to a worker and leave it executing.

    Deliberately does not run the agent inline. The caller is usually an HTTP
    request or a rule sweep, and either would sit blocked for minutes while an
    agent thinks -- long enough that a proxy or a scheduler tick gives up and
    the work is orphaned with no record of why.
    """
    config = operation_type.adapter_config or {}
    agent_task_id = config.get("agent_task_id")
    if not agent_task_id:
        raise OperationValidationError("agent_task adapter requires adapter_config.agent_task_id")

    # Persisted before the enqueue so an operator sees the run working the
    # moment it is dispatched, not whenever a worker happens to pick it up.
    from backend.modules.ontology.operations.agent_progress import (
        record_operation_agent_progress,
    )

    record_operation_agent_progress(
        session,
        run=run,
        counts={"stage": "queued"},
        stage="queued",
        detail=f"agent task {agent_task_id}",
    )
    session.flush()

    return {
        "adapter": "agent_task",
        "agent_task_id": str(agent_task_id),
        "target_entity_id": str(target.id),
        "handed_off": True,
    }


__all__ = [
    "OPERATION_AGENT_PROGRESS_KIND",
    "OperationRunSink",
    "enqueue_agent_task_adapter",
]
