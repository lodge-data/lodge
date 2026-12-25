"""Durable execution checkpoints for external ontology tasks."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.modules.ontology.operations.external_task_protocol import PROTOCOL_VERSION
from backend.modules.ontology.operations.progress import record_operation_progress


def checkpoint_external_task(
    session: Session,
    run: OntologyOperationRun,
    *,
    task_id: str,
    cursor: int,
    observation_count: int,
    snapshot: SpatialWorldSnapshot,
    observation_requirements: list[dict[str, Any]],
) -> None:
    """Persist replay identity plus source-of-truth evidence progress."""

    resource_result = dict((run.result or {}).get("resource_task") or {})
    external_result: dict[str, Any] = {
        "protocol_version": PROTOCOL_VERSION,
        "task_id": task_id,
        "cursor": cursor,
        "observation_count": observation_count,
        "world_snapshot_id": str(snapshot.id),
        "world_snapshot_hash": snapshot.content_hash,
        "status": "executing",
    }
    if observation_requirements:
        external_result["observation_requirements"] = observation_requirements
        satisfied = sum(1 for requirement in observation_requirements if requirement["satisfied"])
        record_operation_progress(
            session,
            run=run,
            operation_kind="ontology_resource_task",
            counts={
                "observations": observation_count,
                "requirements_met": satisfied,
                "requirements_total": len(observation_requirements),
            },
        )
    resource_result["external_task"] = external_result
    run.result = {**dict(run.result or {}), "resource_task": resource_result}
    session.add(run)
    session.commit()


__all__ = ["checkpoint_external_task"]
