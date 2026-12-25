"""Run in-product trigger inputs in a branch without writing Main's inbound ledger."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import BranchScopeViolation, current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError
from backend.modules.managed_pipelines.external_triggers import TRIGGER_PAYLOAD_FINGERPRINT_KEY
from backend.modules.managed_pipelines.runs.execution import start_pipeline_run
from backend.modules.managed_pipelines.trigger_events import (
    TRIGGER_EVENT_ID_FINGERPRINT_KEY,
    canonical_payload_bytes,
)


def _require_selected_branch(branch_id: uuid.UUID) -> None:
    if current_project_branch_id() != branch_id:
        raise BranchScopeViolation("branch trigger must use the selected branch")


def start_branch_trigger_event(
    session: Session,
    *,
    project: Project,
    definition: ManagedPipelineDefinition,
    trigger: ManagedPipelineTrigger,
    branch_id: uuid.UUID,
    event_id: str,
    payload: dict[str, Any],
    payload_bytes: bytes,
    actor_id: uuid.UUID,
) -> tuple[uuid.UUID, bool]:
    """Use the branch-owned run as its audit and idempotency record.

    The caller holds the trigger row lock. Main's delivery ledger is reserved
    for live inbound events and cannot be written from a branch.
    """
    _require_selected_branch(branch_id)
    run_key = f"external:{trigger.id}:{event_id}"
    previous = session.exec(
        select(ManagedPipelineRun)
        .where(col(ManagedPipelineRun.project_id) == project.id)
        .where(owned_by_clause(ManagedPipelineRun, branch_id))
        .where(col(ManagedPipelineRun.definition_id) == definition.id)
        .where(col(ManagedPipelineRun.run_key) == run_key)
    ).first()
    if previous is not None:
        old_payload = (previous.input_fingerprints or {}).get(TRIGGER_PAYLOAD_FINGERPRINT_KEY)
        if (
            not isinstance(old_payload, dict)
            or canonical_payload_bytes(old_payload) != payload_bytes
        ):
            raise ManagedPipelineConflictError("event id was already used")
        return previous.id, True
    config = trigger.config or {}
    run = start_pipeline_run(
        session,
        project=project,
        definition_id=definition.id,
        trigger_reason="webhook",
        actor_id=actor_id,
        trigger_id=trigger.id,
        project_branch_id=branch_id,
        run_key=run_key,
        input_fingerprints={
            TRIGGER_PAYLOAD_FINGERPRINT_KEY: payload,
            TRIGGER_EVENT_ID_FINGERPRINT_KEY: event_id,
        },
        target_node_keys=list(config.get("target_node_keys") or []),
        start_node_keys=list(config.get("start_node_keys") or []),
        include_downstream=True,
        advance_immediately=False,
    )
    return run.id, False
