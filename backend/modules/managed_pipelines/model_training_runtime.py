"""Managed-pipeline runtime for the ``model_train`` step.

The step trains a candidate version of a model on a Data Table, waits for the training run, then
evaluates the candidate on a separate held-out table. Approval stays with a person: Lodge approves
a trained version only on a successful evaluation whose data training never read, so the step
supplies that evaluation and stops there.

A nightly schedule must not mint a new candidate from the same rows each night. The step's input
fingerprint covers its settings, the source version, and a digest of the training and held-out
rows, so a run whose fingerprint equals the last successful run's reuses that run's outputs. When
that run's inputs can no longer be verified its candidate is unreadable, so the step trains again.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.runs.state as _run_state
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.modeling.lifecycle_enums import ModelRunStatus, ModelVersionState
from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.errors import ManagedPipelineModelEvidenceLost
from backend.modules.managed_pipelines.graph.execution import ExecutionNode, node_input_fingerprint
from backend.modules.managed_pipelines.model_parameters import RUN_NODE_PARAMETER, step_parameters
from backend.modules.managed_pipelines.model_snapshot_bridge import seal_model_subject
from backend.modules.managed_pipelines.model_step_common import (
    parse_uuid,
    resolve_step_profile,
    table_binding,
)
from backend.modules.managed_pipelines.model_training_inputs import (
    check_may_start,
    resolve_dataset_tables,
    resolve_model,
    resolve_source_version,
    table_content_digest,
)
from backend.modules.managed_pipelines.node_roles import MODEL_CANDIDATE_VERSION_ROLE
from backend.modules.managed_pipelines.runs.reused_outputs import prepare_reused_output_assets
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.typed_io.common import (
    MODEL_RUN_ASSET_KIND,
    MODEL_VERSION_ASSET_KIND,
)
from backend.modules.modeling.admission import (
    ModelAdmissionError,
    admit_model_run,
    request_model_run_cancel,
)
from backend.modules.modeling.compute_admission import ACTIVE_RUN_STATUSES
from backend.modules.modeling.contracts import ModelInputBinding, ModelRunCreate
from backend.workers.modeling import dispatch_model_run

logger = logging.getLogger(__name__)

#: Output asset roles: the two runs the step starts and the candidate it produces.
TRAINING_RUN_ROLE = "model_training_run"
EVALUATION_RUN_ROLE = "model_evaluation_run"
CANDIDATE_VERSION_ROLE = MODEL_CANDIDATE_VERSION_ROLE


def _asset(assets: list[Any] | None, role: str) -> dict[str, Any] | None:
    return next(
        (asset for asset in assets or [] if isinstance(asset, dict) and asset.get("role") == role),
        None,
    )


def _run(session: Session, asset: dict[str, Any] | None) -> ModelRun | None:
    if asset is None:
        return None
    return session.get(ModelRun, parse_uuid(asset.get("asset_id"), "model_run_id"))


def _admit(
    session: Session, *, model: ModelAsset, actor_id: uuid.UUID, body: ModelRunCreate
) -> ModelRun:
    try:
        return admit_model_run(session, model=model, actor_id=actor_id, body=body, videos={})
    except ModelAdmissionError as exc:
        raise ManagedPipelineValidationError(exc.message) from exc


def _previous_success(
    session: Session, run_node: ManagedPipelineRunNode
) -> ManagedPipelineRunNode | None:
    return session.exec(
        select(ManagedPipelineRunNode)
        .where(
            ManagedPipelineRunNode.definition_id == run_node.definition_id,
            ManagedPipelineRunNode.node_key == run_node.node_key,
            ManagedPipelineRunNode.project_branch_id == run_node.project_branch_id,
            ManagedPipelineRunNode.status == ManagedPipelineRunStatus.SUCCEEDED.value,
            ManagedPipelineRunNode.id != run_node.id,
        )
        .order_by(col(ManagedPipelineRunNode.completed_at).desc())
        .limit(1)
    ).first()


def _digest(
    session: Session, table: DataTable, previous: dict[str, Any] | None, prefix: str
) -> str:
    """The table's row digest, taken from the previous run when it read the same transaction."""

    if previous is not None and previous.get(f"{prefix}_transaction_id") == str(
        table.live_transaction_id
    ):
        return str(previous[f"{prefix}_data_digest"])
    return table_content_digest(session, table)


def _reusable(session: Session, previous: ManagedPipelineRunNode, fingerprint: str) -> bool:
    """Whether the last successful run trained on exactly this data, code and settings."""

    if (previous.input_fingerprints or {}).get("definition_node") != fingerprint:
        return False
    candidate = _asset(previous.output_assets, CANDIDATE_VERSION_ROLE)
    if candidate is None:
        return False
    version = session.get(ModelVersion, parse_uuid(candidate.get("asset_id"), "model_version_id"))
    return version is not None and version.state != ModelVersionState.RETIRED.value


def _reuse(
    session: Session,
    run_node: ManagedPipelineRunNode,
    previous: ManagedPipelineRunNode,
    now: datetime,
) -> None:
    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineConflictError("the pipeline run disappeared")
    subject: ModelRun | ModelVersion | None
    for asset in previous.output_assets or []:
        if asset.get("asset_kind") == MODEL_RUN_ASSET_KIND:
            subject = _run(session, asset)
        elif asset.get("asset_kind") == MODEL_VERSION_ASSET_KIND:
            subject = session.get(
                ModelVersion, parse_uuid(asset.get("asset_id"), "model_version_id")
            )
        else:
            continue
        if subject is None:
            raise ManagedPipelineValidationError("The reused model evidence is unavailable")
        seal_model_subject(session, run_node, subject)
    _run_state.mark_node_running(run_node, now)
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            **(previous.counts or {}),
            "phase": "reused_output",
            "reused_from_run_node_id": str(previous.id),
        },
        output_assets=prepare_reused_output_assets(session, previous, run, now=now),
    )
    session.add(run_node)


def dispatch_model_train_node(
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
        raise ManagedPipelineConflictError("model training requires an attributable actor")
    config = definition_node.config
    model = resolve_model(session, project=project, config=config)
    # A code bundle trains by running a version's code; Lodge-managed training starts fresh.
    source = (
        resolve_source_version(session, model=model, config=config)
        if model.task_type == "video_events"
        else None
    )
    training, evaluation = resolve_dataset_tables(
        session,
        project=project,
        config=config,
        run_nodes=run_nodes,
        branch_id=run_node.project_branch_id,
    )
    previous = _previous_success(session, run_node)
    previous_training = _asset(previous.output_assets if previous else None, TRAINING_RUN_ROLE)
    identity: dict[str, str | None] = {
        "source_model_version_id": str(source.id) if source is not None else None,
        "training_data_digest": _digest(session, training, previous_training, "training"),
        "evaluation_data_digest": (
            _digest(session, evaluation, previous_training, "evaluation")
            if evaluation is not None
            else None
        ),
    }
    fingerprint = node_input_fingerprint(definition_node, identity)
    run_node.input_fingerprints = {"definition_node": fingerprint}
    if (
        previous is not None
        and config.get("train_when_unchanged") is not True
        and _reusable(session, previous, fingerprint)
    ):
        try:
            # The savepoint discards evidence sealed before a later subject was refused.
            with session.begin_nested():
                _reuse(session, run_node, previous, now)
            return
        except ManagedPipelineModelEvidenceLost:
            logger.info(
                "model_train node %s retrains: the inputs of run node %s are unverifiable",
                run_node.id,
                previous.id,
            )
    profile_override, profile = resolve_step_profile(
        session, project=project, model=model, raw_profile_id=config.get("compute_profile_id")
    )
    body = ModelRunCreate(
        run_kind="train",
        compute_profile_id=profile_override,
        max_runtime_seconds=config.get("max_runtime_seconds") or profile.max_runtime_seconds,
        inputs=[table_binding("train", training)],
        source_model_version_id=source.id if source is not None else None,
        parameters={
            **step_parameters(config.get("parameters")),
            RUN_NODE_PARAMETER: str(run_node.id),
        },
    )
    check_may_start(
        session,
        project=project,
        model=model,
        actor_id=actor_id,
        body=body,
        definition_id=run_node.definition_id,
    )
    training_run = _admit(session, model=model, actor_id=actor_id, body=body)
    _run_state.mark_node_running(run_node, now)
    run_node.output_assets = [
        {
            "asset_kind": MODEL_RUN_ASSET_KIND,
            "asset_id": str(training_run.id),
            "role": TRAINING_RUN_ROLE,
            **identity,
            "training_transaction_id": str(training.live_transaction_id),
            "evaluation_table_id": str(evaluation.id) if evaluation is not None else None,
            "evaluation_transaction_id": (
                str(evaluation.live_transaction_id) if evaluation is not None else None
            ),
        }
    ]
    run_node.counts = {"phase": "training", "model_run_id": str(training_run.id)}
    session.add(run_node)
    session.flush()
    session.commit()
    dispatch_model_run(training_run.id)


def _fail(
    session: Session,
    run_node: ManagedPipelineRunNode,
    now: datetime,
    run: ModelRun | None,
    what: str,
) -> bool:
    if run is None:
        message = f"the {what} run disappeared"
        status = ManagedPipelineRunStatus.FAILED.value
    else:
        seal_model_subject(session, run_node, run)
        reason = run.terminal_error_message or run.terminal_error_code or "no reason given"
        message = f"{what} {run.status}: {reason}"
        status = (
            ManagedPipelineRunStatus.CANCELLED.value
            if run.status == ModelRunStatus.CANCELLED.value
            else ManagedPipelineRunStatus.FAILED.value
        )
    _run_state.mark_node_failed(run_node, now=now, message=message, status=status)
    session.add(run_node)
    return True


def _progress(
    session: Session, run_node: ManagedPipelineRunNode, phase: str, run: ModelRun
) -> None:
    seal_model_subject(session, run_node, run)
    run_node.counts = {
        **(run_node.counts or {}),
        "phase": phase,
        "model_run_id": str(run.id),
        "run_phase": run.phase,
        "progress": run.progress,
        "reserved_cost_microusd": run.reserved_cost_microusd,
        "accrued_cost_microusd": run.accrued_cost_microusd,
    }


def _succeed(
    session: Session, run_node: ManagedPipelineRunNode, now: datetime, assets: list[dict[str, Any]]
) -> bool:
    candidate = _asset(assets, CANDIDATE_VERSION_ROLE) or {}
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            "phase": "candidate_ready",
            "model_version_id": candidate.get("asset_id"),
            "version": candidate.get("version"),
        },
        output_assets=assets,
    )
    session.add(run_node)
    return True


def _start_evaluation(
    session: Session,
    *,
    training_run: ModelRun,
    training_asset: dict[str, Any],
    candidate: ModelVersion,
) -> ModelRun:
    """Evaluate the candidate on the held-out snapshot recorded when training started."""

    model = session.get(ModelAsset, training_run.model_id)
    project = session.get(Project, training_run.project_id)
    if model is None or project is None:
        raise ManagedPipelineValidationError("the model or its project disappeared")
    body = ModelRunCreate(
        run_kind="evaluate",
        compute_profile_id=training_run.compute_profile_id,
        max_runtime_seconds=training_run.max_runtime_seconds,
        inputs=[
            ModelInputBinding(
                role="evaluation",
                table_id=parse_uuid(training_asset["evaluation_table_id"], "evaluation_table_id"),
                transaction_id=parse_uuid(
                    training_asset["evaluation_transaction_id"], "evaluation_transaction_id"
                ),
            )
        ],
        source_model_version_id=candidate.id,
        parameters=dict(training_run.run_spec.get("parameters") or {}),
    )
    check_may_start(
        session, project=project, model=model, actor_id=training_run.requested_by, body=body
    )
    # Admitted inside the pipeline tick and claimed by the next model-run recovery sweep: the
    # tick's transaction commits after this returns, so an immediate dispatch could not see it.
    # The savepoint discards a half-made admission (spend reservation) when it is refused.
    with session.begin_nested():
        return _admit(session, model=model, actor_id=training_run.requested_by, body=body)


def _after_training(
    session: Session,
    run_node: ManagedPipelineRunNode,
    now: datetime,
    training_run: ModelRun,
    training_asset: dict[str, Any],
) -> bool:
    """Training finished: fail, finish without a held-out table, or start the evaluation."""

    seal_model_subject(session, run_node, training_run)
    if training_run.status != ModelRunStatus.SUCCEEDED.value:
        return _fail(session, run_node, now, training_run, "training")
    candidate = (
        session.get(ModelVersion, training_run.output_model_version_id)
        if training_run.output_model_version_id is not None
        else None
    )
    if candidate is None:
        _run_state.mark_node_failed(
            run_node, now=now, message="training finished without a candidate version"
        )
        session.add(run_node)
        return True
    seal_model_subject(session, run_node, candidate)
    candidate_asset = {
        "asset_kind": MODEL_VERSION_ASSET_KIND,
        "asset_id": str(candidate.id),
        "role": CANDIDATE_VERSION_ROLE,
        "model_id": str(candidate.model_id),
        "version": candidate.version,
    }
    if training_asset.get("evaluation_table_id") is None:
        return _succeed(session, run_node, now, [training_asset, candidate_asset])
    try:
        evaluation_run = _start_evaluation(
            session, training_run=training_run, training_asset=training_asset, candidate=candidate
        )
    except ManagedPipelineValidationError as exc:
        run_node.output_assets = [training_asset, candidate_asset]
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message=f"version {candidate.version} was trained but not evaluated: {exc}",
        )
        session.add(run_node)
        return True
    run_node.output_assets = [
        training_asset,
        candidate_asset,
        {
            "asset_kind": MODEL_RUN_ASSET_KIND,
            "asset_id": str(evaluation_run.id),
            "role": EVALUATION_RUN_ROLE,
        },
    ]
    _progress(session, run_node, "evaluating", evaluation_run)
    session.add(run_node)
    return False


def reconcile_model_train_node(
    session: Session, run_node: ManagedPipelineRunNode, now: datetime
) -> bool:
    """Advance the step; True once it reached a terminal state."""

    training_asset = _asset(run_node.output_assets, TRAINING_RUN_ROLE)
    training_run = _run(session, training_asset)
    if training_asset is None or training_run is None:
        return _fail(session, run_node, now, None, "training")
    evaluation_asset = _asset(run_node.output_assets, EVALUATION_RUN_ROLE)
    if evaluation_asset is None:
        if training_run.status in ACTIVE_RUN_STATUSES:
            _progress(session, run_node, "training", training_run)
            session.add(run_node)
            return False
        return _after_training(session, run_node, now, training_run, training_asset)
    held_out_run = _run(session, evaluation_asset)
    if held_out_run is None:
        return _fail(session, run_node, now, None, "held-out evaluation")
    if held_out_run.status in ACTIVE_RUN_STATUSES:
        _progress(session, run_node, "evaluating", held_out_run)
        session.add(run_node)
        return False
    if held_out_run.status != ModelRunStatus.SUCCEEDED.value:
        return _fail(session, run_node, now, held_out_run, "held-out evaluation")
    return _succeed(session, run_node, now, list(run_node.output_assets or []))


def cancel_model_train_node(session: Session, run_node: ManagedPipelineRunNode) -> None:
    for role in (EVALUATION_RUN_ROLE, TRAINING_RUN_ROLE):
        run = _run(session, _asset(run_node.output_assets, role))
        if run is not None and run.status in ACTIVE_RUN_STATUSES:
            request_model_run_cancel(session, run=run, actor_id=run.requested_by)
