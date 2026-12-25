"""Authenticated external spatial-task bridge for ontology resource tasks."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

from sqlmodel import Session

from backend.config import settings
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.modules.assets import AssetKind
from backend.modules.events.bus import emit_domain_event
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_artifacts import (
    enforce_input_artifact_policy,
    parse_input_artifact_bindings,
    resolve_input_artifacts,
    upload_input_artifacts,
)
from backend.modules.ontology.operations.external_task_checkpoint import (
    checkpoint_external_task,
)
from backend.modules.ontology.operations.external_task_completion import complete_external_task
from backend.modules.ontology.operations.external_task_context import (
    parse_world_snapshot_parameter,
    resolve_external_task_context,
)
from backend.modules.ontology.operations.external_task_observation_requirements import (
    audit_observation_requirements,
    bind_observation_requirements,
    enforce_observation_requirements,
    parse_observation_requirements,
)
from backend.modules.ontology.operations.external_task_observations import (
    external_task_observation_rows,
)
from backend.modules.ontology.operations.external_task_protocol import (
    PROTOCOL_VERSION,
    ExternalTaskClient,
    ExternalTaskStatus,
)
from backend.modules.ontology.operations.external_task_reconstruction import (
    parse_reconstruction_projection_config,
)
from backend.modules.ontology.operations.external_task_result_metrics import (
    parse_result_metric_requirements,
)
from backend.modules.ontology.operations.external_task_verification import (
    bind_verification_criteria,
    parse_verification_criteria,
)
from backend.modules.ontology.operations.external_task_world_assets import (
    upload_complete_world_inputs,
)
from backend.modules.ontology.operations.external_task_world_inputs import (
    enforce_world_snapshot_policy,
    world_snapshot_entity_ids,
)
from backend.modules.ontology.operations.progress import record_operation_progress
from backend.modules.ontology.spatial.coverage_evidence import (
    persist_spatial_coverage_evidence,
)
from backend.modules.ontology.spatial.observation_evidence import persist_spatial_evidence
from backend.modules.ontology.spatial.placements import project_spatial_observations

MAX_TASK_PARAMETERS_BYTES = 16 * 1024
MAX_TASK_OBSERVATIONS = 10_000
_ENDPOINT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TASK_TYPE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class ExternalTaskCancelled(Exception):
    """The Lodge operation was cancelled while its external task was running."""


def validate_external_task_config(config: dict[str, Any]) -> None:
    try:
        uuid.UUID(str(config.get("site_model_id")))
    except (TypeError, ValueError) as exc:
        raise OperationValidationError("external_task requires a valid site_model_id") from exc
    endpoint_id = config.get("endpoint_id")
    if not isinstance(endpoint_id, str) or not _ENDPOINT_ID.fullmatch(endpoint_id):
        raise OperationValidationError("external_task requires a valid endpoint_id")
    task_type = config.get("task_type")
    if not isinstance(task_type, str) or not _TASK_TYPE.fullmatch(task_type):
        raise OperationValidationError("external_task requires a valid task_type")
    timeout = config.get("task_timeout_seconds", 300)
    poll = config.get("poll_interval_seconds", 0.5)
    if not isinstance(timeout, (int, float)) or not 5 <= float(timeout) <= 3600:
        raise OperationValidationError(
            "external_task task_timeout_seconds must be between 5 and 3600"
        )
    if not isinstance(poll, (int, float)) or not 0.1 <= float(poll) <= 10:
        raise OperationValidationError(
            "external_task poll_interval_seconds must be between 0.1 and 10"
        )
    parameters = config.get("task_parameters", {})
    if not isinstance(parameters, dict):
        raise OperationValidationError("external_task task_parameters must be an object")
    try:
        encoded = json.dumps(parameters, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            "external_task task_parameters must be JSON serializable"
        ) from exc
    if len(encoded.encode("utf-8")) > MAX_TASK_PARAMETERS_BYTES:
        raise OperationValidationError("external_task task_parameters exceed 16 KiB")
    parse_input_artifact_bindings(config)
    parse_reconstruction_projection_config(config)
    parse_observation_requirements(config)
    parse_result_metric_requirements(config)
    parse_verification_criteria(config)
    parse_world_snapshot_parameter(config)


def execute_external_task(
    session: Session,
    *,
    run: OntologyOperationRun,
    roles: dict[str, tuple[Entity, ...]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Execute one external task and project its governed spatial observations."""

    validate_external_task_config(config)
    entities_by_id = {
        entity.id: entity for role_entities in roles.values() for entity in role_entities
    }
    if not entities_by_id:
        raise OperationValidationError("external_task resolved no role entities")
    if run.target_entity_id not in entities_by_id:
        raise OperationValidationError("external_task roles must include the operation target")
    endpoint = settings.external_task_endpoints.get(str(config["endpoint_id"]))
    if endpoint is None:
        raise OperationValidationError(
            f"external task endpoint {config['endpoint_id']!r} is not configured"
        )
    entities = tuple(entities_by_id.values())
    input_artifacts = resolve_input_artifacts(
        session,
        run=run,
        config=config,
        max_input_bytes=endpoint.max_input_bytes,
    )
    model, root, snapshot, bindings = resolve_external_task_context(
        session,
        run=run,
        entities=entities,
        config=config,
    )
    payload: dict[str, Any] = {
        "protocol_version": PROTOCOL_VERSION,
        "operation_run_id": str(run.id),
        "task_type": config["task_type"],
        "world_snapshot": {
            "id": str(snapshot.id),
            "content_hash": snapshot.content_hash,
            "captured_at": snapshot.snapshot["captured_at"],
            "site_model_id": str(model.id),
        },
        "roles": {
            name: [_entity_payload(entity, bindings[entity.id]) for entity in members]
            for name, members in roles.items()
        },
        "root_frame": {"entity_id": str(root.id), "name": root.canonical_name},
        "parameters": dict(config.get("task_parameters") or {}),
    }
    observation_requirements = bind_observation_requirements(config, roles)
    if observation_requirements:
        payload["observation_requirements"] = observation_requirements
    result_metric_requirements = parse_result_metric_requirements(config)
    if result_metric_requirements:
        payload["result_metric_requirements"] = result_metric_requirements
    verification_criteria = bind_verification_criteria(session, run=run, config=config)
    if verification_criteria:
        payload["verification_criteria"] = verification_criteria
    timeout = float(config.get("task_timeout_seconds", 300))
    poll_interval = float(config.get("poll_interval_seconds", 0.5))
    deadline = time.monotonic() + timeout
    allowed_entities = world_snapshot_entity_ids(snapshot)
    allowed_frames = allowed_entities
    observation_count = 0
    cursor = 0
    previous_progress: tuple[str | None, str | None] | None = None

    with ExternalTaskClient(endpoint) as task_client:
        if input_artifacts:
            enforce_input_artifact_policy(session, run=run, artifacts=input_artifacts)
        enforce_world_snapshot_policy(session, run=run, snapshot=snapshot)
        record_operation_progress(
            session,
            run=run,
            operation_kind="ontology_resource_task",
            stage="input_transfer",
            detail=(
                "Transferring frozen world snapshot"
                + (
                    f" and {len(input_artifacts)} governed input "
                    f"artifact{'s' if len(input_artifacts) != 1 else ''}"
                    if input_artifacts
                    else ""
                )
            ),
        )
        session.commit()

        def cancel_check() -> None:
            _raise_if_cancelled(session, run)

        world_inputs = upload_complete_world_inputs(
            session,
            task_client,
            run=run,
            task_id=str(run.id),
            snapshot=snapshot,
            max_input_bytes=endpoint.max_input_bytes,
            file_input_bytes=sum(artifact.file.size_bytes for artifact in input_artifacts),
            cancel_check=cancel_check,
        )
        file_inputs = upload_input_artifacts(
            task_client,
            task_id=str(run.id),
            artifacts=input_artifacts,
            cancel_check=cancel_check,
        )
        payload["input_artifacts"] = [*world_inputs, *file_inputs]
        status = task_client.submit(payload)
        if status.task_id != str(run.id):
            raise OperationValidationError("external task endpoint changed task identity")
        task_id = status.task_id
        requirement_audits = audit_observation_requirements(
            session,
            run=run,
            bound_requirements=observation_requirements,
        )
        checkpoint_external_task(
            session,
            run,
            task_id=task_id,
            cursor=cursor,
            observation_count=0,
            snapshot=snapshot,
            observation_requirements=requirement_audits,
        )
        while True:
            session.refresh(run)
            if run.cancel_requested_at is not None:
                task_client.cancel(task_id)
                raise ExternalTaskCancelled("external task cancelled")
            try:
                _validate_task_budget(
                    status=status,
                    observation_count=observation_count,
                    now=time.monotonic(),
                    deadline=deadline,
                    timeout=timeout,
                )
            except OperationValidationError:
                task_client.cancel(task_id)
                raise
            if status.task_id != task_id:
                raise OperationValidationError("external task endpoint changed task identity")
            expected_cursor = cursor + len(status.observations)
            if status.cursor != expected_cursor:
                raise OperationValidationError(
                    "external task endpoint returned an invalid observation cursor"
                )
            if status.observations:
                observation_count += _project_observations(
                    session,
                    run=run,
                    status=status,
                    site_model_id=model.id,
                    snapshot=snapshot,
                    allowed_entities=allowed_entities,
                    allowed_frames=allowed_frames,
                )
                cursor = status.cursor
                requirement_audits = audit_observation_requirements(
                    session,
                    run=run,
                    bound_requirements=observation_requirements,
                )
                checkpoint_external_task(
                    session,
                    run,
                    task_id=task_id,
                    cursor=cursor,
                    observation_count=observation_count,
                    snapshot=snapshot,
                    observation_requirements=requirement_audits,
                )
            progress = (status.stage, status.detail)
            if progress != previous_progress and (status.stage or status.detail):
                record_operation_progress(
                    session,
                    run=run,
                    operation_kind="ontology_resource_task",
                    stage=status.stage or status.status,
                    detail=status.detail or f"External task {status.status}",
                )
                session.commit()
                previous_progress = progress
            if status.has_more:
                status = task_client.status(task_id, after=cursor)
                continue
            if status.status == "succeeded":
                requirement_audits = audit_observation_requirements(
                    session,
                    run=run,
                    bound_requirements=observation_requirements,
                )
                enforce_observation_requirements(requirement_audits)
                return complete_external_task(
                    session,
                    client=task_client,
                    endpoint=endpoint,
                    status=status,
                    run=run,
                    model=model,
                    root=root,
                    role_entities=entities,
                    config=config,
                    task_id=task_id,
                    snapshot=snapshot,
                    observation_count=observation_count,
                    observation_requirements=requirement_audits,
                    verification_criteria=verification_criteria,
                    input_artifacts=payload.get("input_artifacts", []),
                    cancel_check=lambda: _raise_if_cancelled(session, run),
                )
            if status.status in {"failed", "cancelled"}:
                detail = status.error or status.detail or f"External task {status.status}"
                if status.status == "cancelled":
                    raise ExternalTaskCancelled(detail)
                raise OperationValidationError(detail)
            time.sleep(poll_interval)
            status = task_client.status(task_id, after=cursor)


def _validate_task_budget(
    *,
    status: ExternalTaskStatus,
    observation_count: int,
    now: float,
    deadline: float,
    timeout: float,
) -> None:
    if now >= deadline:
        raise OperationValidationError(f"External task exceeded {timeout:g} seconds")
    if observation_count + len(status.observations) > MAX_TASK_OBSERVATIONS:
        raise OperationValidationError(
            f"External task exceeded {MAX_TASK_OBSERVATIONS} observations"
        )


def _raise_if_cancelled(session: Session, run: OntologyOperationRun) -> None:
    session.refresh(run)
    if run.cancel_requested_at is not None:
        raise ExternalTaskCancelled("external task cancelled during input transfer")


def _entity_payload(entity: Entity, binding: dict[str, Any]) -> dict[str, Any]:
    return {
        "entity_id": str(entity.id),
        "name": entity.canonical_name,
        "position_m": binding["position_m"],
        "orientation_quaternion_xyzw": binding["orientation_quaternion"],
        "geometry": binding["geometry"],
    }


def _project_observations(
    session: Session,
    *,
    run: OntologyOperationRun,
    status: ExternalTaskStatus,
    site_model_id: uuid.UUID,
    snapshot: SpatialWorldSnapshot,
    allowed_entities: set[uuid.UUID],
    allowed_frames: set[uuid.UUID],
) -> int:
    evidence_rows, resolved_rows, coverage_rows = external_task_observation_rows(
        status,
        allowed_entities=allowed_entities,
        allowed_frames=allowed_frames,
        operation_created_at=run.created_at,
    )
    for evidence in evidence_rows:
        persist_spatial_evidence(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            project_branch_id=run.project_branch_id,
            site_model_id=site_model_id,
            source_operation_run_id=run.id,
            evidence=evidence,
        )
    inserted_coverage_count = 0
    for coverage_evidence in coverage_rows:
        coverage_write = persist_spatial_coverage_evidence(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            project_branch_id=run.project_branch_id,
            site_model_id=site_model_id,
            source_operation_run_id=run.id,
            evidence=coverage_evidence,
        )
        inserted_coverage_count += int(coverage_write.inserted)
    if inserted_coverage_count:  # mutation-gate: uncovered - integration-tested branch
        emit_domain_event(
            session,
            verb="ontology.spatial.coverage_observed",
            actor_id=run.executed_by,
            asset_kind=AssetKind.ONTOLOGY_OPERATION.value,
            asset_id=run.id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            payload={
                "site_model_id": str(site_model_id),
                "observation_count": inserted_coverage_count,
            },
        )
    count = 0
    if resolved_rows:
        count = project_spatial_observations(
            session,
            project_id=run.project_id,
            source_asset_id=run.id,
            observations=resolved_rows,
            actor_id=run.executed_by,
            projector_id="resource_task:external_task",
            source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
            trigger_kind="external_task_observation",
            site_model_id=site_model_id,
            projection_metadata={
                "world_snapshot_id": str(snapshot.id),
                "world_snapshot_hash": snapshot.content_hash,
                "external_task_id": status.task_id,
            },
        )
    session.commit()
    if count != len(resolved_rows):
        raise OperationValidationError(
            "one or more external observations were outside the site model"
        )
    return len(evidence_rows) + len(coverage_rows)
