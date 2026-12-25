"""Managed-pipeline runtime for governed asynchronous model prediction.

A ``model_predict`` step scores one prediction input with an approved model version: either a
Data Table, or (for video events models) a project video plus an optional context Data Table such
as the game's play-by-play.  Each input names exactly one source: a fixed id in the step's
configuration (which may be a ``$trigger`` binding, so one pipeline run per uploaded video works)
or the Data Table an upstream step produced.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session

import backend.modules.managed_pipelines.runs.state as _run_state
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelRun,
    ModelVersion,
)
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.graph.execution import ExecutionNode, node_input_fingerprint
from backend.modules.managed_pipelines.identity_guard import (
    guard_identity_table,
    validate_identity_guard,
)
from backend.modules.managed_pipelines.model_parameters import (
    RUN_NODE_PARAMETER,
    step_parameters,
)
from backend.modules.managed_pipelines.model_step_common import (
    actor_principal,
    parse_uuid,
    resolve_step_profile,
    scoped_table,
    table_binding,
)
from backend.modules.managed_pipelines.node_roles import MODEL_PREDICTIONS_ROLE
from backend.modules.managed_pipelines.runs.assets import first_output_asset
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.modeling.admission import (
    ModelAdmissionError,
    admit_model_run,
    request_model_run_cancel,
)
from backend.modules.modeling.contracts import ModelInputBinding, ModelRunCreate
from backend.modules.modeling.prediction_mappings import (
    PredictionMappingError,
    checked_template_id,
    ensure_prediction_mapping,
    template_mapping,
)
from backend.modules.modeling.run_inputs import AuthorizedVideo
from backend.workers.modeling import dispatch_model_run

#: Config key naming the mapping each new prediction table is given.
OUTPUT_MAPPING_TEMPLATE_KEY = "output_mapping_template_id"


def _configured_table(
    session: Session,
    *,
    project: Project,
    config: dict,
    id_field: str,
    upstream_field: str,
    run_nodes: dict[str, ManagedPipelineRunNode],
    project_branch_id: uuid.UUID | None,
) -> DataTable | None:
    """The Data Table named by ``id_field``, or produced by the step named in ``upstream_field``."""
    raw_id = config.get(id_field)
    if raw_id in (None, ""):
        upstream_key = config.get(upstream_field)
        if upstream_key in (None, ""):
            return None
        if not isinstance(upstream_key, str):
            raise ManagedPipelineValidationError(f"{upstream_field} must be a string")
        asset = first_output_asset(run_nodes, upstream_key, asset_kind="datatable")
        if asset is None:
            raise ManagedPipelineValidationError(
                f"upstream node {upstream_key!r} did not produce a Data Table"
            )
        raw_id = asset["asset_id"]
    return scoped_table(
        session,
        project=project,
        raw_id=raw_id,
        field=id_field,
        project_branch_id=project_branch_id,
        label="model prediction",
    )


def _authorized_video(
    session: Session, *, project: Project, video_id: uuid.UUID, actor_id: uuid.UUID
) -> AuthorizedVideo:
    """Check the pipeline's actor may read the video's bytes, exactly as the runs API does.

    The runner receives the video, so a pipeline must not be a way around the video's
    audience or file access: the check runs as the actor, confined to this project.
    """
    from fastapi import HTTPException

    from backend.api.modeling.run_input_access import authorize_video

    user = actor_principal(session, project, actor_id)
    try:
        return authorize_video(session, project_id=project.id, video_id=video_id, user=user)
    except HTTPException as exc:
        raise ManagedPipelineValidationError(
            "prediction video is not readable by the pipeline's actor"
        ) from exc


def dispatch_model_predict_node(
    session: Session,
    *,
    project: Project,
    definition_node: ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: uuid.UUID | None,
    now: datetime,
) -> None:
    if actor_id is None:
        raise ManagedPipelineConflictError("model prediction requires an attributable actor")
    version = session.get(
        ModelVersion,
        parse_uuid(definition_node.config.get("model_version_id"), "model_version_id"),
    )
    if version is None or version.project_id != project.id or version.state != "approved":
        raise ManagedPipelineValidationError("approved model version is missing or out of scope")
    model = session.get(ModelAsset, version.model_id)
    if model is None or model.project_id != project.id:
        raise ManagedPipelineValidationError("model asset is missing or out of scope")
    raw_profile_id = definition_node.config.get("compute_profile_id")
    _override, profile = resolve_step_profile(
        session, project=project, model=model, raw_profile_id=raw_profile_id
    )
    branch_id = run_node.project_branch_id
    config = definition_node.config
    raw_video = config.get("prediction_video_id")
    videos: dict[uuid.UUID, AuthorizedVideo] = {}
    fingerprint: dict[str, str] = {
        "model_version_id": str(version.id),
        "model_artifact_sha256": version.artifact_sha256,
        "resolved_compute_profile_id": str(profile.id),
    }
    if raw_video not in (None, ""):
        video_id = parse_uuid(raw_video, "prediction_video_id")
        videos[video_id] = _authorized_video(
            session, project=project, video_id=video_id, actor_id=actor_id
        )
        inputs = [ModelInputBinding(role="prediction", kind="video", video_id=video_id)]
        fingerprint["prediction_video_id"] = str(video_id)
    else:
        table = _configured_table(
            session,
            project=project,
            config=config,
            id_field="input_datatable_id",
            upstream_field="upstream_node_key",
            run_nodes=run_nodes,
            project_branch_id=branch_id,
        )
        if table is None:
            raise ManagedPipelineValidationError("model_predict has no prediction input")
        inputs = [table_binding("prediction", table)]
        fingerprint["input_transaction_id"] = str(table.live_transaction_id)
    context = _configured_table(
        session,
        project=project,
        config=config,
        id_field="context_datatable_id",
        upstream_field="context_upstream_node_key",
        run_nodes=run_nodes,
        project_branch_id=branch_id,
    )
    if context is not None:
        inputs.append(table_binding("context", context))
        fingerprint["context_transaction_id"] = str(context.live_transaction_id)
    # Checked before admission so a bad template fails the step without spending compute.
    template_id = _output_mapping_template_id(session, project=project, config=config)
    if "identity_guard" in config:
        if template_id is None:
            raise ManagedPipelineValidationError(
                "Record identity guard requires an output mapping template"
            )
        template = template_mapping(
            session, template_id, project_id=project.id, tenant_id=project.tenant_id
        )
        validate_identity_guard(config["identity_guard"], template)
    body = ModelRunCreate(
        run_kind="batch_predict",
        compute_profile_id=(profile.id if raw_profile_id not in (None, "") else None),
        requested_instances=int(config.get("requested_instances") or 1),
        max_runtime_seconds=int(config.get("max_runtime_seconds") or profile.max_runtime_seconds),
        inputs=inputs,
        source_model_version_id=version.id,
        parameters={
            **step_parameters(config.get("parameters")),
            RUN_NODE_PARAMETER: str(run_node.id),
        },
    )
    try:
        model_run = admit_model_run(
            session, model=model, actor_id=actor_id, body=body, videos=videos
        )
    except ModelAdmissionError as exc:
        raise ManagedPipelineValidationError(exc.message) from exc
    _run_state.mark_node_running(run_node, now)
    run_node.input_fingerprints = {
        "definition_node": node_input_fingerprint(definition_node, fingerprint)
    }
    model_run_asset: dict[str, Any] = {
        "asset_kind": "model_run",
        "asset_id": str(model_run.id),
        "role": "model_prediction_run",
    }
    if template_id is not None:
        model_run_asset[OUTPUT_MAPPING_TEMPLATE_KEY] = str(template_id)
    if "identity_guard" in config:
        model_run_asset["identity_guard"] = config["identity_guard"]
    run_node.output_assets = [model_run_asset]
    run_node.counts = {"phase": "queued", "model_run_id": str(model_run.id)}
    session.add(run_node)
    session.flush()
    session.commit()
    dispatch_model_run(model_run.id)


def reconcile_model_predict_node(
    session: Session,
    run_node: ManagedPipelineRunNode,
    now: datetime,
) -> bool:
    model_run = _model_run(session, run_node)
    if model_run is None:
        _run_state.mark_node_failed(run_node, now=now, message="model prediction run disappeared")
        session.add(run_node)
        return True
    run_node.counts = {
        "phase": model_run.phase,
        "model_run_id": str(model_run.id),
        "progress": model_run.progress,
        "reserved_cost_microusd": model_run.reserved_cost_microusd,
        "accrued_cost_microusd": model_run.accrued_cost_microusd,
    }
    if model_run.status in {"queued", "provisioning", "running", "cancelling"}:
        session.add(run_node)
        return False
    if model_run.status == "succeeded" and model_run.output_datatable_id is not None:
        template_id = _template_from_run_node(run_node)
        if template_id is not None:
            try:
                guard = (model_run_asset(run_node) or {}).get("identity_guard")
                if guard is not None:
                    project = session.get(Project, model_run.project_id)
                    table = session.get(DataTable, model_run.output_datatable_id)
                    transaction = (model_run.provider_state or {}).get("prediction_transaction_id")
                    if (
                        project is None
                        or table is None
                        or table.project_id != project.id
                        or not transaction
                        or str(table.live_transaction_id) != str(transaction)
                    ):
                        raise ManagedPipelineValidationError(
                            "The prediction snapshot changed; retry before mapping"
                        )
                    template = template_mapping(
                        session, template_id, project_id=project.id, tenant_id=project.tenant_id
                    )
                    guard_identity_table(
                        session, project=project, mapping=template, table=table,
                        config=guard, transaction_id=table.live_transaction_id,
                    )
                ensure_prediction_mapping(session, run=model_run, template_id=template_id)
            except (PredictionMappingError, ManagedPipelineValidationError) as exc:
                _run_state.mark_node_failed(run_node, now=now, message=str(exc))
                session.add(run_node)
                return True
        # The output is the stable per-(model, input, branch) prediction table;
        # this run's predictions are its newest snapshot transaction, which is
        # what downstream nodes read as the table's live data.
        prediction = {
            "asset_kind": "datatable",
            "asset_id": str(model_run.output_datatable_id),
            "role": MODEL_PREDICTIONS_ROLE,
            "model_run_id": str(model_run.id),
            "model_version_id": str(model_run.source_model_version_id),
        }
        transaction_id = (model_run.provider_state or {}).get("prediction_transaction_id")
        if transaction_id:
            prediction["transaction_id"] = str(transaction_id)
        _run_state.mark_node_succeeded(
            run_node,
            now=now,
            counts=run_node.counts,
            output_assets=[prediction],
        )
    else:
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message=model_run.terminal_error_message or f"model run {model_run.status}",
            status=(
                ManagedPipelineRunStatus.CANCELLED.value
                if model_run.status == "cancelled"
                else ManagedPipelineRunStatus.FAILED.value
            ),
        )
    session.add(run_node)
    return True


def cancel_model_predict_node(session: Session, run_node: ManagedPipelineRunNode) -> None:
    model_run = _model_run(session, run_node)
    if model_run is not None:
        request_model_run_cancel(session, run=model_run, actor_id=model_run.requested_by)


def _output_mapping_template_id(
    session: Session, *, project: Project, config: dict
) -> uuid.UUID | None:
    try:
        return checked_template_id(
            session,
            config.get(OUTPUT_MAPPING_TEMPLATE_KEY),
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
    except PredictionMappingError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc


def model_run_asset(run_node: ManagedPipelineRunNode) -> dict | None:
    """The ``model_run`` output asset a model step records when it starts its run."""
    for asset in run_node.output_assets or []:
        if isinstance(asset, dict) and asset.get("asset_kind") == "model_run":
            return asset
    return None


def _template_from_run_node(run_node: ManagedPipelineRunNode) -> uuid.UUID | None:
    raw = (model_run_asset(run_node) or {}).get(OUTPUT_MAPPING_TEMPLATE_KEY)
    return None if raw in (None, "") else parse_uuid(raw, OUTPUT_MAPPING_TEMPLATE_KEY)


def _model_run(session: Session, run_node: ManagedPipelineRunNode) -> ModelRun | None:
    asset = model_run_asset(run_node)
    if asset is None:
        return None
    return session.get(ModelRun, parse_uuid(asset.get("asset_id"), "model_run_id"))
