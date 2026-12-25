"""Governed live-model decisions inside operational ontology actions."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.authz.capabilities import Capability
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelInferenceRequest
from backend.modules.assets import AssetKind
from backend.modules.modeling.inference import (
    ModelInferenceError,
    admit_inference,
    execute_inference,
)
from backend.modules.modeling.serving_intents import (
    deployment_usable,
    protect_inference_properties,
)
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.operations.authority import (
    run_authorizing_capabilities,
    run_effect_scope,
    run_write_authority,
    writing_actor_id,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.progress import record_operation_progress
from backend.modules.ontology.operations.protected_values import effect_properties
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)

logger = logging.getLogger(__name__)
OPERATION_MODEL_INFERENCE_PROGRESS_KIND = "ontology_operation_model_inference"
_INPUT_SOURCES = frozenset({"target_property", "parameter"})
_OUTPUT_SOURCES = frozenset({"prediction", "probabilities"})


def validate_model_inference_config(config: dict[str, Any]) -> None:
    """Reject ambiguous mappings before an operation type is persisted."""
    try:
        uuid.UUID(str(config.get("deployment_id") or ""))
    except ValueError as exc:
        raise OperationValidationError(
            "model_inference adapter requires a UUID deployment_id"
        ) from exc
    inputs = config.get("input_mapping")
    if not isinstance(inputs, dict) or not inputs or len(inputs) > 256:
        raise OperationValidationError(
            "model_inference input_mapping must contain 1 to 256 model columns"
        )
    for column, locator in inputs.items():
        if not isinstance(column, str) or not column.strip() or not isinstance(locator, dict):
            raise OperationValidationError("model_inference input mappings are invalid")
        if set(locator) != {"source", "key"}:
            raise OperationValidationError(
                "each model_inference input mapping requires only source and key"
            )
        if locator.get("source") not in _INPUT_SOURCES:
            raise OperationValidationError(
                "model_inference input source must be target_property or parameter"
            )
        if not isinstance(locator.get("key"), str) or not locator["key"].strip():
            raise OperationValidationError("model_inference input mapping key is required")
    outputs = config.get("output_mapping")
    if not isinstance(outputs, dict) or not outputs or len(outputs) > 16:
        raise OperationValidationError(
            "model_inference output_mapping must contain 1 to 16 target properties"
        )
    for property_name, source in outputs.items():
        if not isinstance(property_name, str) or not property_name.strip():
            raise OperationValidationError("model_inference output property names are required")
        if source not in _OUTPUT_SOURCES:
            raise OperationValidationError(
                "model_inference output source must be prediction or probabilities"
            )


def enqueue_model_inference(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Admit one inference request transactionally, then hand it to a worker."""
    config = dict(operation_type.adapter_config or {})
    validate_model_inference_config(config)
    deployment_id = uuid.UUID(str(config["deployment_id"]))
    deployment = session.get(ModelDeployment, deployment_id)
    if deployment is None or deployment.project_id != run.project_id:
        raise OperationValidationError("model deployment is unavailable")
    # The request is recorded in the ambient scope, which must be the run's own.
    if current_project_branch_id() != run.project_branch_id or not deployment_usable(
        session, deployment, run.project_branch_id
    ):
        raise OperationValidationError("model deployment belongs to a different project branch")
    authority = run_authorizing_capabilities(session, run)
    if Capability.MODEL_INFER.value not in authority:
        raise OperationPolicyError("operation authorizer may not run model inference")
    row = _build_input_row(session, deployment=deployment, config=config, run=run, target=target)
    requested_by = run.approved_by or run.executed_by or run.proposed_by
    admission = admit_inference(
        session,
        deployment_id=deployment.id,
        actor_id=requested_by,
        idempotency_key=f"ontology-operation:{run.id}",
        rows=[row],
        operation_run_id=run.id,
        source_refs=[
            {
                "asset_kind": "entity",
                "asset_id": str(target.id),
                "properties": sorted(
                    locator["key"]
                    for locator in config["input_mapping"].values()
                    if locator["source"] == "target_property"
                ),
            }
        ],
        output_targets=[
            {
                "asset_kind": "entity",
                "asset_id": str(target.id),
                "properties": sorted(config["output_mapping"]),
            }
        ],
    )
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
        stage="queued",
        detail=f"inference request {admission.request_id}",
    )
    session.flush()
    return {
        "adapter": "model_inference",
        "deployment_id": str(deployment.id),
        "model_version_id": str(deployment.model_version_id),
        "inference_request_id": str(admission.request_id),
        "target_entity_id": str(target.id),
        "handed_off": True,
    }


def _build_input_row(
    session: Session,
    *,
    deployment: ModelDeployment,
    config: dict[str, Any],
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    version = session.get(ModelVersion, deployment.model_version_id)
    if version is None:
        raise OperationValidationError("deployed model version is unavailable")
    columns = (
        version.input_schema.get("columns") if isinstance(version.input_schema, dict) else None
    )
    expected = {
        str(column["name"])
        for column in columns or []
        if isinstance(column, dict) and isinstance(column.get("name"), str)
    }
    mapping = config["input_mapping"]
    if not expected or set(mapping) != expected:
        raise OperationValidationError(
            "model_inference input_mapping must exactly match the deployed model input columns"
        )
    values = {
        "target_property": effect_properties(
            session,
            target,
            {
                locator["key"]
                for locator in mapping.values()
                if locator["source"] == "target_property"
            },
        ),
        "parameter": dict(run.parameters or {}),
    }
    row: dict[str, Any] = {}
    for column, locator in mapping.items():
        source = values[locator["source"]]
        key = locator["key"]
        if key not in source:
            raise OperationValidationError(
                f"model_inference input {column!r} references missing {locator['source']} {key!r}"
            )
        row[column] = source[key]
    return row


def execute_model_inference(session: Session, *, run_id: uuid.UUID) -> None:
    """Invoke the admitted request, then atomically apply effects and prediction writeback."""
    from backend.modules.ontology.operations.run_scope import load_operation_run

    run = load_operation_run(session, run_id)
    if run is None:
        logger.warning("Operation model inference: run %s is gone", run_id)
        return
    if run.status != "executing":
        return
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    if operation_type is None or target is None:
        _fail(session, run, "operation model inference context is unavailable")
        return
    if run.cancel_requested_at is not None:
        _cancel(session, run)
        return
    try:
        request_id = uuid.UUID(str(dict(run.result or {}).get("inference_request_id") or ""))
    except ValueError:
        _fail(session, run, "operation inference request is unavailable")
        return
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
        stage="running",
        detail=f"invoking inference request {request_id}",
    )
    session.commit()
    try:
        response = execute_inference(request_id)
    except ModelInferenceError as exc:
        _fail(session, run, f"{exc.code}: {exc.message}")
        return
    session.refresh(run)
    session.refresh(target)
    if run.cancel_requested_at is not None:
        _cancel(session, run)
        return
    try:
        with session.begin_nested(), run_effect_scope(session, run):
            _apply_result(
                session,
                run=run,
                operation_type=operation_type,
                target=target,
                response=response,
            )
    except Exception as exc:  # noqa: BLE001 - durable operation failure is the boundary
        logger.exception("Operation model inference writeback failed for run %s", run.id)
        _fail(session, run, str(exc))


def _apply_result(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    target: Entity,
    response: Any,
) -> None:
    from backend.modules.ontology.operations.effects import execute_effect_schema
    from backend.modules.ontology.operations.object_state import ensure_object_state
    from backend.modules.ontology.operations.run_execution import _apply_resulting_state

    if len(response.predictions) != 1:
        raise OperationValidationError(
            "operation model inference must return exactly one prediction"
        )
    prediction = response.predictions[0]
    output_mapping = dict((operation_type.adapter_config or {})["output_mapping"])
    properties = {name: prediction[source] for name, source in output_mapping.items()}
    deployment = session.get(ModelDeployment, response.deployment_id)
    if deployment is None or deployment.project_id != run.project_id:
        raise OperationValidationError("model deployment disappeared before writeback")
    request = session.get(ModelInferenceRequest, response.request_id)
    if request is None or request.project_id != run.project_id or request.status != "succeeded":
        raise OperationValidationError("the original inference output is unavailable")
    protect_inference_properties(session, request)
    projection_run, envelope = start_projection_run(
        session,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        source_asset_kind=AssetKind.MODEL,
        source_asset_id=deployment.model_id,
        source_locator={
            "kind": "model_inference_request",
            "request_id": str(response.request_id),
            "deployment_id": str(response.deployment_id),
            "model_version_id": str(response.model_version_id),
            "input_sha256": response.input_sha256,
            "output_sha256": response.output_sha256,
        },
        trigger_kind="ontology_operation",
        projector_id="ontology_operation:model_inference",
        write_scope=f"ontology_operation_model_inference:{run.id}",
        actor_id=writing_actor_id(run),
    )
    effect_result = execute_effect_schema(
        session,
        operation_type=operation_type,
        run=run,
        target=target,
    )
    apply_action_writeback(
        session,
        target,
        properties=properties,
        authority=run_write_authority(session, run),
        actor_id=writing_actor_id(run),
        operation_run_id=run.id,
        projection_envelope=envelope,
    )
    if operation_type.resulting_state:
        object_state = ensure_object_state(
            session,
            target,
            actor_kind="operation",
            actor_id=writing_actor_id(run),
            operation_run_id=run.id,
        )
        _apply_resulting_state(
            session,
            object_state=object_state,
            target=target,
            run=run,
            resulting_state=operation_type.resulting_state,
            effect_result=effect_result,
        )
    complete_projection_run(session, projection_run)
    run.status = "succeeded"
    run.executed_at = utcnow()
    run.error = None
    run.result = {
        **dict(run.result or {}),
        "prediction": prediction,
        "prediction_writeback": properties,
        "input_sha256": response.input_sha256,
        "output_sha256": response.output_sha256,
        "accrued_cost_microusd": response.accrued_cost_microusd,
        "graph_effects": effect_result,
    }
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
        stage="succeeded",
        status="completed",
        detail=f"inference request {response.request_id}",
    )
    _record_terminal(session, run, "succeeded")


def _fail(session: Session, run: OntologyOperationRun, error: str) -> None:
    run.status = "failed"
    run.error = error
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
        stage="failed",
        status="failed",
        detail=error,
    )
    _record_terminal(session, run, "failed", error_kind="ModelInferenceOperationError")


def _cancel(session: Session, run: OntologyOperationRun) -> None:
    run.status = "cancelled"
    run.error = None
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
        stage="cancelled",
        status="cancelled",
    )
    _record_terminal(session, run, "cancelled")


def _record_terminal(
    session: Session,
    run: OntologyOperationRun,
    outcome: str,
    *,
    error_kind: str | None = None,
) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    payload = (
        run.result if outcome == "succeeded" else ({"error": run.error} if run.error else None)
    )
    _record_event(session, run, outcome, actor_id=run.executed_by, payload=payload)
    _emit_outcome(
        session,
        run,
        outcome,
        actor_id=run.executed_by,
        error_kind=error_kind,
    )


__all__ = [
    "OPERATION_MODEL_INFERENCE_PROGRESS_KIND",
    "enqueue_model_inference",
    "execute_model_inference",
    "validate_model_inference_config",
]
