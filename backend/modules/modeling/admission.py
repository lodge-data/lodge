"""Model creation and fail-closed compute admission.

The API never accepts a caller-authored dataset hash or storage path. Every
binding is resolved to an existing Lodge transaction, and the persisted
manifest records its exact immutable storage identity before Azure sees it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelRunStatus
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.metering.compute_reservation import ComputeRefused
from backend.modules.modeling.compute_admission import (
    ACTIVE_RUN_STATUSES,
    ComputeAdmissionError,
    admit_compute,
)
from backend.modules.modeling.contracts import ModelAssetCreate, ModelRunCreate
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.lifecycle_lanes import wake_if_idle
from backend.modules.modeling.run_inputs import (
    AuthorizedVideo,
    column_names,
    resolve_run_inputs,
    resolve_transaction,
)
from backend.modules.modeling.run_metering import reserve_model_run_compute
from backend.modules.modeling.source_overlay import prepare_run_overlay
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def create_model_asset(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    body: ModelAssetCreate,
) -> ModelAsset:
    """Create a model contract from an authoritative table transaction.

    A video events model has no training table: its versions are uploaded code
    bundles, and its inputs are declared by each bundle.
    """

    if body.task_type == "video_events":
        return _persist_model(
            session,
            body=body,
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=project_branch_id,
            actor_id=actor_id,
            input_schema={"inputs": {"prediction": "video"}},
            output_schema={"outputs": {"predictions": {"format": "parquet"}}},
            event_payload={"task_type": body.task_type},
        )
    assert (
        body.training_table_id is not None
        and body.training_transaction_id is not None
        and body.target_column is not None
    )
    _table, transaction = resolve_transaction(
        session,
        project_id=project_id,
        project_branch_id=project_branch_id,
        table_id=body.training_table_id,
        transaction_id=body.training_transaction_id,
    )
    names = column_names(transaction.schema_snapshot)
    required = {
        body.target_column,
        *(value for value in (body.entity_key_column, body.event_time_column) if value is not None),
    }
    missing = sorted(required - names)
    if missing:
        raise ModelAdmissionError(
            "columns_not_found",
            f"Training snapshot does not contain columns: {', '.join(missing)}",
        )
    input_columns = [
        column
        for column in transaction.schema_snapshot
        if isinstance(column, dict) and column.get("name") != body.target_column
    ]
    output_schema: dict[str, Any]
    if body.task_type == "classification":
        output_schema = {
            "columns": [
                {"name": "prediction", "type": "string"},
                {"name": "probabilities", "type": "object"},
            ]
        }
    else:
        output_schema = {"columns": [{"name": "prediction", "type": "number"}]}
    return _persist_model(
        session,
        body=body,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
        actor_id=actor_id,
        input_schema={"columns": input_columns},
        output_schema=output_schema,
        event_payload={
            "task_type": body.task_type,
            "training_table_id": str(body.training_table_id),
            "training_transaction_id": str(body.training_transaction_id),
        },
    )


def _persist_model(
    session: Session,
    *,
    body: ModelAssetCreate,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    input_schema: dict[str, Any],
    output_schema: dict[str, Any],
    event_payload: dict[str, Any],
) -> ModelAsset:
    model = ModelAsset(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
        name=body.name,
        description=body.description,
        task_type=body.task_type,
        target_column=body.target_column,
        entity_key_column=body.entity_key_column,
        event_time_column=body.event_time_column,
        input_schema=input_schema,
        output_schema=output_schema,
        training_spec=dict(body.training_spec),
        release_policy=dict(body.release_policy),
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(model)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            "model.created",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=project_id,
            tenant_id=tenant_id,
            payload=event_payload,
        ),
    )
    return model


def admit_model_run(
    session: Session,
    *,
    model: ModelAsset,
    actor_id: uuid.UUID,
    body: ModelRunCreate,
    videos: dict[uuid.UUID, AuthorizedVideo] | None = None,
) -> ModelRun:
    """Resolve immutable inputs, reserve quota, and persist a queued run.

    ``videos`` holds every video the request binds, already checked for the
    caller's right to read its bytes.
    """

    branch_id = current_project_branch_id()
    visible_model = visible_scoped_row_or_none(session, ModelAsset, model.id)
    if visible_model is None or visible_model.id != model.id:
        raise ModelAdmissionError("model_not_found", "Model not found", status_code=404)
    if body.run_kind != "batch_predict" and not is_owned_by(model, branch_id, session):
        raise ModelAdmissionError(
            "branch_model_required",
            "Training and evaluation require a model owned by the selected branch",
            status_code=409,
        )

    try:
        compute = admit_compute(session, model=model, body=body)
    except ComputeAdmissionError as exc:
        raise ModelAdmissionError(exc.code, exc.message, status_code=exc.status_code) from exc
    profile = compute.profile
    policy = compute.policy
    estimated_cost = compute.reserved_cost_microusd
    now = compute.admitted_at

    if body.source_model_version_id is not None:
        from backend.models.modeling.lifecycle import ModelVersion
        from backend.modules.modeling.snapshot_access import require_version

        version = session.get(ModelVersion, body.source_model_version_id)
        if version is None or version.model_id != model.id:
            raise ModelAdmissionError(
                "model_version_not_found", "Model version not found", status_code=404
            )
        require_version(session, version)
    run_id = uuid.uuid4()
    # Last check before the run exists: an Azure run's worst case is reserved
    # as the tenant's compute, so an exhausted allowance refuses it here.
    try:
        reserve_model_run_compute(
            run_id=run_id,
            tenant_id=model.tenant_id,
            project_id=model.project_id,
            profile=profile,
            reserved_cost_microusd=estimated_cost,
        )
    except ComputeRefused as exc:
        raise ModelAdmissionError(exc.code, exc.message, status_code=exc.status_code) from exc
    overlay = prepare_run_overlay(model, body, run_id)
    resolved_inputs = resolve_run_inputs(
        session,
        model=model,
        profile=profile,
        body=body,
        project_branch_id=branch_id,
        videos=videos or {},
        overlay_manifest=overlay.manifest if overlay is not None else None,
    )
    run_spec = {
        "schema_version": 1,
        "run_id": str(run_id),
        "model_id": str(model.id),
        "model_config_version": model.config_version,
        "run_kind": body.run_kind,
        "task_type": model.task_type,
        "target_column": model.target_column,
        "entity_key_column": model.entity_key_column,
        "event_time_column": model.event_time_column,
        "training_spec": model.training_spec,
        "parameters": body.parameters,
        "source_overlay": overlay.summary if overlay is not None else None,
        "source_model_version_id": (
            str(body.source_model_version_id) if body.source_model_version_id else None
        ),
        "compute": {
            "profile_id": str(profile.id),
            "selection_source": compute.selection_source,
            "provider": profile.provider,
            "region": profile.region,
            "instance_type": profile.instance_type,
            "tier": profile.tier,
            "instances": body.requested_instances,
            "max_runtime_seconds": body.max_runtime_seconds,
            "environment_id": profile.environment_id,
            "code_id": profile.code_id,
            "runner_kind": profile.runner_kind,
            "runner_module": profile.runner_module,
            "gpu_count_per_instance": profile.gpu_count_per_instance,
        },
        "inputs": resolved_inputs,
        "admission": {
            "policy_id": str(policy.id),
            "reserved_cost_microusd": estimated_cost,
            "currency": "USD",
            "admitted_at": now.isoformat(),
            "requested_by": str(actor_id),
        },
    }
    manifest_bytes = _canonical_json(run_spec)
    manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()
    manifest_key = f"models/runs/{run_id}/input-{manifest_hash}.json"
    output_prefix = f"models/runs/{run_id}/outputs"
    # The model row is the authoritative storage owner. A system administrator
    # acting without a tenant header has no ambient tenant scope, so bind it here.
    try:
        with project_storage_scope(model.tenant_id, model.project_id):
            get_object_storage().put(manifest_key, manifest_bytes, content_type="application/json")
    except ObjectStorageError as exc:
        raise ModelAdmissionError(
            "run_manifest_unavailable",
            "The run manifest could not be stored; no run was created",
            status_code=503,
        ) from exc
    run = ModelRun(
        id=run_id,
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=branch_id,
        model_id=model.id,
        run_kind=body.run_kind,
        status=ModelRunStatus.QUEUED.value,
        phase="admitted",
        progress={"message": "Compute reservation accepted", "percent": 0},
        compute_profile_id=profile.id,
        requested_instances=body.requested_instances,
        max_runtime_seconds=body.max_runtime_seconds,
        provider=profile.provider,
        input_bindings=resolved_inputs,
        run_spec=run_spec,
        input_manifest_key=manifest_key,
        input_manifest_sha256=manifest_hash,
        output_prefix=output_prefix,
        source_model_version_id=body.source_model_version_id,
        reserved_cost_microusd=estimated_cost,
        requested_by=actor_id,
        admitted_at=now,
    )
    session.add(run)
    session.flush()
    from backend.modules.modeling.snapshot_access import register_run

    register_run(session, run)
    publish_and_persist(
        session,
        build_domain_event(
            "model.run.queued",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=model.project_id,
            tenant_id=model.tenant_id,
            payload={
                "run_id": str(run.id),
                "run_kind": run.run_kind,
                "compute_profile_id": str(profile.id),
                "runtime_selection_source": compute.selection_source,
                "reserved_cost_microusd": estimated_cost,
                "input_manifest_sha256": manifest_hash,
            },
        ),
    )
    return run


def request_model_run_cancel(
    session: Session,
    *,
    run: ModelRun,
    actor_id: uuid.UUID,
) -> ModelRun:
    """Persist an idempotent cooperative cancellation request."""

    if run.status not in ACTIVE_RUN_STATUSES:
        return run
    if run.cancel_requested_at is None:
        run.cancel_requested_at = utcnow()
    run.status = ModelRunStatus.CANCELLING.value
    run.phase = "cancellation_requested"
    run.progress = {**run.progress, "message": "Cancellation requested"}
    wake_if_idle(run)
    session.add(run)
    publish_and_persist(
        session,
        build_domain_event(
            "model.run.cancel_requested",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=run.model_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            payload={"run_id": str(run.id)},
        ),
    )
    return run
