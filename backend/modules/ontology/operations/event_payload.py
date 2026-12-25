"""The fields every operation-run event carries.

Activity feeds and rules read these events, so each names the action
("ran Expedite part") as well as its ids. Built once here so the run's own
outcome, its approval request and the notification adapter agree.
"""

from __future__ import annotations

from typing import Any

from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)


def operation_event_payload(
    run: OntologyOperationRun, operation_type: OntologyOperationTypeDefinition | None
) -> dict[str, Any]:
    return {
        "operation_run_id": str(run.id),
        "operation_type_id": str(run.operation_type_id),
        "operation": operation_type.name if operation_type else None,
        "operation_display_name": operation_type.display_name if operation_type else None,
        "project_branch_id": (str(run.project_branch_id) if run.project_branch_id else None),
    }
