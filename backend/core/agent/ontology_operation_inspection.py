"""Inspection of governed ontology operation runs, limited to what the agent may disclose."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.core.agent.ontology_operation_tools import _run_payload
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operation_progress import OperationProgress
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.execution_cancellation import pending_cancellation_requests

#: Shown in place of a run's error when its target cannot be disclosed.
WITHHELD_ERROR = "This run's details are unavailable."


def inspect_operation_run(session: Session, run: OntologyOperationRun) -> dict[str, Any]:
    """Return one run with status, disclosable result, and live progress."""
    return inspect_operation_runs(session, [run])[0]


def inspect_operation_runs(
    session: Session, runs: list[OntologyOperationRun]
) -> list[dict[str, Any]]:
    """Batch-inspect runs without mixing their exact branch scopes."""
    by_branch: dict[uuid.UUID | None, list[OntologyOperationRun]] = {}
    for run in runs:
        by_branch.setdefault(run.project_branch_id, []).append(run)

    by_id: dict[uuid.UUID, dict[str, Any]] = {}
    for branch_id, branch_runs in by_branch.items():
        with project_branch_scope(branch_id):
            by_id.update(_inspect_branch_runs(session, branch_runs))
    return [by_id[run.id] for run in runs]


def run_target_ids(run: OntologyOperationRun) -> set[uuid.UUID]:
    targets = {run.target_entity_id}
    for value in run.target_entity_ids or []:
        targets.add(uuid.UUID(str(value)))
    return targets


def _inspect_branch_runs(
    session: Session, runs: list[OntologyOperationRun]
) -> dict[uuid.UUID, dict[str, Any]]:
    """A run whose target the agent may not disclose keeps only its lifecycle fields.

    Parameters, results, citations, errors and progress detail can quote the
    target, so they are emptied exactly as for a run whose target no longer
    exists.
    """
    type_ids = {run.operation_type_id for run in runs}
    target_ids = {run.target_entity_id for run in runs}
    withheld_targets: set[uuid.UUID] = set()
    for project_id in {run.project_id for run in runs}:
        withheld_targets |= agent_hidden_ids(
            session,
            project_id,
            AssetKind.ENTITY,
            {
                target
                for run in runs
                if run.project_id == project_id
                for target in run_target_ids(run)
            },
        )
    types = {
        row.id: row
        for row in session.exec(
            select(OntologyOperationTypeDefinition).where(
                col(OntologyOperationTypeDefinition.id).in_(type_ids)
            )
        ).all()
    }
    targets = {
        row.id: row
        for row in session.exec(select(Entity).where(col(Entity.id).in_(target_ids))).all()
    }
    progress = {
        row.operation_id: row
        for row in session.exec(
            select(OperationProgress).where(
                col(OperationProgress.operation_id).in_({run.id for run in runs})
            )
        ).all()
    }
    cancellation_requests = pending_cancellation_requests(session, runs)

    inspected: dict[uuid.UUID, dict[str, Any]] = {}
    for run in runs:
        payload = _run_payload(run)
        if payload["cancel_requested_at"] is None and run.id in cancellation_requests:
            payload["cancel_requested_at"] = cancellation_requests[run.id].isoformat()
        operation_type = types.get(run.operation_type_id)
        if operation_type is not None:
            payload["operation_name"] = operation_type.name
            payload["operation_display_name"] = operation_type.display_name
        target = targets.get(run.target_entity_id)
        target_withheld = bool(run_target_ids(run) & withheld_targets)
        if target is not None and not target_withheld:
            payload["target_entity_name"] = target.canonical_name
        if target_withheld:
            payload["parameters"] = {}
            payload["policy_decision"] = {}
            payload["result"] = {}
            payload["source_refs"] = []
            if payload["error"] is not None:
                payload["error"] = WITHHELD_ERROR
        current_progress = progress.get(run.id)
        progress_detail = current_progress.detail if current_progress else None
        if target_withheld:
            progress_detail = None
        payload.update(
            {
                "progress_status": current_progress.status if current_progress else None,
                "progress_stage": current_progress.stage if current_progress else None,
                "progress_detail": progress_detail,
                "progress_stages_completed": (
                    current_progress.stages_completed if current_progress else 0
                ),
            }
        )
        inspected[run.id] = payload
    return inspected


__all__ = ["inspect_operation_run", "inspect_operation_runs", "run_target_ids"]
