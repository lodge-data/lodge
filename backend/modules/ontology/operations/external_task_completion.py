"""Finalize a succeeded external task inside its owning operation transaction."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.config.external_tasks import ExternalTaskEndpoint
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.modules.assets import AssetKind
from backend.modules.events.bus import emit_domain_event
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_outputs import (
    materialize_output_artifacts,
    output_file_payload,
    parse_output_artifacts,
)
from backend.modules.ontology.operations.external_task_protocol import (
    PROTOCOL_VERSION,
    ExternalTaskClient,
    ExternalTaskStatus,
)
from backend.modules.ontology.operations.external_task_reconstruction import (
    project_external_reconstruction,
)
from backend.modules.ontology.operations.external_task_result_metrics import (
    evaluate_result_metrics,
    failed_result_metric_names,
)
from backend.modules.ontology.operations.external_task_spatial_outcome import (
    spatial_outcome_result,
    validated_spatial_outcome,
)
from backend.modules.ontology.operations.external_task_verification import (
    build_verification_assessment,
    failed_verification_criterion_ids,
)
from backend.modules.ontology.operations.progress import record_operation_progress


def complete_external_task(
    session: Session,
    *,
    client: ExternalTaskClient,
    endpoint: ExternalTaskEndpoint,
    status: ExternalTaskStatus,
    run: OntologyOperationRun,
    model: SiteModelVersion,
    root: Entity,
    role_entities: tuple[Entity, ...],
    config: dict[str, Any],
    task_id: str,
    snapshot: SpatialWorldSnapshot,
    observation_count: int,
    observation_requirements: list[dict[str, Any]],
    verification_criteria: list[dict[str, Any]],
    input_artifacts: list[dict[str, Any]],
    cancel_check: Callable[[], None],
) -> dict[str, Any]:
    """Materialize declared outputs and project any configured typed result."""

    result_metric_evaluation = evaluate_result_metrics(status.result, config)
    result: dict[str, Any] = {
        "execution_kind": "external_spatial_task",
        "protocol_version": PROTOCOL_VERSION,
        "endpoint_id": config["endpoint_id"],
        "task_type": config["task_type"],
        "task_id": task_id,
        "world_snapshot_id": str(snapshot.id),
        "world_snapshot_hash": snapshot.content_hash,
        "site_model_id": str(model.id),
        "observation_count": observation_count,
        "input_artifacts": input_artifacts,
        "output_artifacts": [],
        "result": status.result,
    }
    if observation_requirements:
        result["observation_requirements"] = observation_requirements
    if result_metric_evaluation is not None:
        result["result_metric_evaluation"] = result_metric_evaluation
    failed_metrics = failed_result_metric_names(result_metric_evaluation)
    if failed_metrics and not verification_criteria:
        _checkpoint_rejected_result(session, run=run, result=result)
        raise OperationValidationError(
            "external task failed configured result metrics: " + ", ".join(failed_metrics)
        )

    declarations = parse_output_artifacts(
        status.result,
        max_output_bytes=endpoint.max_output_bytes,
    )
    files = []
    if declarations:
        record_operation_progress(
            session,
            run=run,
            operation_kind="ontology_resource_task",
            stage="output_transfer",
            detail=(
                f"Receiving {len(declarations)} governed output "
                f"artifact{'s' if len(declarations) != 1 else ''}"
            ),
        )
        session.commit()
        files = materialize_output_artifacts(
            session,
            client=client,
            task_id=task_id,
            run=run,
            declarations=declarations,
            cancel_check=cancel_check,
        )
    files_by_name = {
        declaration["name"]: file for declaration, file in zip(declarations, files, strict=True)
    }
    verification_assessment = build_verification_assessment(
        criteria=verification_criteria,
        metric_evaluation=result_metric_evaluation,
        evidence_files=files_by_name,
        run=run,
        model=model,
        snapshot=snapshot,
    )
    if verification_assessment is not None:
        result["verification_assessment"] = verification_assessment
        emit_domain_event(
            session,
            verb="ontology.verification.assessed",
            actor_id=run.executed_by,
            asset_kind=AssetKind.ONTOLOGY_OPERATION.value,
            asset_id=run.id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            payload={
                "status": verification_assessment["status"],
                "site_model_id": str(model.id),
                "world_snapshot_id": str(snapshot.id),
                "criterion_ids": [
                    row["criterion_id"] for row in verification_assessment["criteria"]
                ],
                "decision_effect": "evidence_only",
            },
        )
    failed_criteria = failed_verification_criterion_ids(verification_assessment)
    if failed_metrics or failed_criteria:
        result["output_artifacts"] = [
            output_file_payload(file, name=declaration["name"])
            for declaration, file in zip(declarations, files, strict=True)
        ]
        _checkpoint_rejected_result(session, run=run, result=result)
        failures = failed_criteria or failed_metrics
        raise OperationValidationError(
            "external task did not satisfy governed verification criteria: "
            + ", ".join(failures)
        )
    reconstruction = project_external_reconstruction(
        session,
        run=run,
        source_model=model,
        root=root,
        role_entities=role_entities,
        output_files=files_by_name,
        config=config,
        external_task_id=task_id,
    )
    outcome_entity_ids, visual_node_paths = _snapshot_outcome_scope(snapshot)
    spatial_outcome = validated_spatial_outcome(
        spatial_outcome_result(status.result, output_files=files_by_name),
        allowed_entity_ids=outcome_entity_ids,
        root_frame_entity_id=root.id,
        allowed_visual_node_paths=visual_node_paths,
    )
    result["output_artifacts"] = [
        output_file_payload(file, name=declaration["name"])
        for declaration, file in zip(declarations, files, strict=True)
    ]
    if reconstruction is not None:
        result["reconstruction"] = reconstruction
    if spatial_outcome is not None:
        result["spatial_outcome"] = spatial_outcome
    return result


def _snapshot_outcome_scope(
    snapshot: SpatialWorldSnapshot,
) -> tuple[set[uuid.UUID], dict[uuid.UUID, set[tuple[str, ...]]]]:
    entity_ids: set[uuid.UUID] = set()
    visual_node_paths: dict[uuid.UUID, set[tuple[str, ...]]] = {}
    entities = snapshot.snapshot.get("entities")
    if not isinstance(entities, list):
        raise OperationValidationError("external task world snapshot has no entities")
    for raw_entity in entities:
        if not isinstance(raw_entity, dict):
            raise OperationValidationError(
                "external task world snapshot contains an invalid entity"
            )
        try:
            entity_id = uuid.UUID(str(raw_entity.get("id")))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(
                "external task world snapshot contains an invalid entity identity"
            ) from exc
        entity_ids.add(entity_id)
        geometry = raw_entity.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("kind") != "glb":
            continue
        raw_paths = geometry.get("visual_node_paths", [])
        if not isinstance(raw_paths, list):
            raise OperationValidationError("external task geometry node manifest is invalid")
        paths: set[tuple[str, ...]] = set()
        for raw_path in raw_paths:
            if not isinstance(raw_path, list) or not all(
                isinstance(segment, str) for segment in raw_path
            ):
                raise OperationValidationError("external task geometry node manifest is invalid")
            paths.add(tuple(raw_path))
        visual_node_paths[entity_id] = paths
    return entity_ids, visual_node_paths


def _checkpoint_rejected_result(
    session: Session,
    *,
    run: OntologyOperationRun,
    result: dict[str, Any],
) -> None:
    """Retain complete worker evidence before the operation fails closed."""

    resource_result = dict((run.result or {}).get("resource_task") or {})
    resource_result["external_task"] = result
    run.result = {**dict(run.result or {}), "resource_task": resource_result}
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind="ontology_resource_task",
        stage="result_evaluation",
        detail="External task result failed configured acceptance metrics",
        status="failed",
    )
    session.commit()


__all__ = ["complete_external_task"]
