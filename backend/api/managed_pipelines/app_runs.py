"""Run an explicitly approved pipeline trigger as the signed-in app user."""

import hashlib
import uuid
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.managed_pipelines.app_run_access import (
    _app_definition,
    _owned_app_run,
    _verify_app_run_read,
    _verify_input_assets,
    allows_app_runs,
    app_trigger_clause,
)
from backend.api.managed_pipelines.app_run_schemas import (
    AppPipelineCancelRead,
    AppPipelineNodeProgress,
    AppPipelineNodeRead,
    AppPipelineRunRead,
    AppPipelineTriggerRead,
)
from backend.api.managed_pipelines.contracts import _RUN_TERMINAL_STATUSES
from backend.api.managed_pipelines.helpers import _to_http_error
from backend.api.managed_pipelines.trigger_runs import TriggerRunStartRequest
from backend.core.auth.base import AuthUser
from backend.core.jobs.cancel_flag import (
    is_run_cancel_requested,
    runs_with_cancel_requested,
    set_run_cancel_flag,
)
from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.models.modeling.lifecycle import ModelRun
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineTrigger,
)
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.branch_trigger_events import start_branch_trigger_event
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.external_triggers import TRIGGER_PAYLOAD_FINGERPRINT_KEY
from backend.modules.managed_pipelines.model_runtime import model_run_asset
from backend.modules.managed_pipelines.trigger_events import (
    TriggerRateLimitedError,
    admit_trigger_event,
    locked_webhook_triggers,
    start_trigger_event_run,
    validate_trigger_inputs,
)
from backend.modules.managed_pipelines.typed_io.common import coerce_uuid
from backend.modules.permissions.data_access.record_admission import visible_ids
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

router = APIRouter(prefix="/projects/{project_id}", tags=["pipeline-app-runs"])


def _model_run_id(node: ManagedPipelineRunNode) -> uuid.UUID | None:
    """The model run a running step started, from the output asset it records at dispatch."""
    asset = model_run_asset(node) if node.status == "running" else None
    return coerce_uuid(asset.get("asset_id")) if asset is not None else None


def _model_progress(run: Any) -> AppPipelineNodeProgress:
    progress = run.progress or {}
    percent = progress.get("percent")
    return AppPipelineNodeProgress(
        phase=run.phase,
        stage=progress.get("runner_phase") or None,
        percent=float(percent) if isinstance(percent, (int, float)) else None,
        message=progress.get("message") or None,
        updated_at=run.updated_at,
    )


def _read_runs(session, runs: list[ManagedPipelineRun]) -> list[AppPipelineRunRead]:
    """The app view of several runs, with one node query and one cancel-flag read for all.

    A running step that started a model run carries that run's live progress:
    the step's own counts only refresh when the pipeline next advances.
    """
    if not runs:
        return []
    run_nodes = session.exec(
        select(ManagedPipelineRunNode)
        .where(col(ManagedPipelineRunNode.run_id).in_([run.id for run in runs]))
        .order_by(col(ManagedPipelineRunNode.node_key))
    ).all()
    wanted = {run_id for node in run_nodes if (run_id := _model_run_id(node)) is not None}
    model_runs: dict[uuid.UUID | None, Any] = {}
    if wanted:
        # Polled every few seconds: read only the columns progress needs.
        query = select(ModelRun.id, ModelRun.phase, ModelRun.progress, ModelRun.updated_at)
        rows = session.exec(query.where(col(ModelRun.id).in_(wanted))).all()
        model_runs = {row.id: row for row in rows}
    nodes = defaultdict(list)
    for node in run_nodes:
        model_run = model_runs.get(_model_run_id(node))
        nodes[node.run_id].append(
            AppPipelineNodeRead(
                name=node.node_key,
                status=node.status,
                started_at=node.started_at,
                progress=_model_progress(model_run) if model_run is not None else None,
            )
        )
    cancelling = runs_with_cancel_requested([run.id for run in runs])
    return [
        AppPipelineRunRead(
            id=run.id,
            definition_id=run.definition_id,
            status=run.status,
            error=run.terminal_error_summary,
            cancel_requested=run.id in cancelling,
            nodes=nodes[run.id],
            inputs=(run.input_fingerprints or {}).get(TRIGGER_PAYLOAD_FINGERPRINT_KEY),
            created_at=run.created_at,
        )
        for run in runs
    ]


def _read_run(session, run: ManagedPipelineRun) -> AppPipelineRunRead:
    return _read_runs(session, [run])[0]


@router.get("/pipeline-triggers", response_model=list[AppPipelineTriggerRead])
def list_app_pipeline_triggers(
    project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> list[AppPipelineTriggerRead]:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.run")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        rows = session.exec(
            select(ManagedPipelineDefinition, ManagedPipelineTrigger)
            .join(ManagedPipelineTrigger)
            .where(
                ManagedPipelineDefinition.project_id == project_id,
                col(ManagedPipelineDefinition.archived_at).is_(None),
                ManagedPipelineDefinition.triggers_enabled == True,  # noqa: E712
                ManagedPipelineTrigger.trigger_type == "webhook",
                ManagedPipelineTrigger.enabled == True,  # noqa: E712
            )
        ).all()
        readable = visible_ids(
            session, project_id, AssetKind.WORKFLOW_AUTOMATION, [d.id for d, _ in rows]
        )
        return [
            AppPipelineTriggerRead(
                definition_id=definition.id,
                trigger_key=trigger.trigger_key,
                name=definition.name,
                input_schema=trigger.config["payload_schema"],
            )
            for definition, trigger in rows
            if definition.id in readable and allows_app_runs(trigger)
        ]


@router.post(
    "/pipeline-triggers/{definition_id}/{trigger_key}/runs",
    response_model=AppPipelineRunRead,
    status_code=202,
)
def start_app_pipeline_run(
    project_id: uuid.UUID,
    definition_id: uuid.UUID,
    trigger_key: str,
    body: TriggerRunStartRequest,
    user: AuthUser = Depends(get_current_user),
) -> AppPipelineRunRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="pipeline.run")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_MATERIALIZE
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_MATERIALIZE
        )
        definition = _app_definition(session, project_id, definition_id)
        if not definition.triggers_enabled:
            raise HTTPException(409, "Pipeline is paused")
        triggers = locked_webhook_triggers(session, definition_id, trigger_key)
        if not triggers or not allows_app_runs(triggers[0]):
            raise HTTPException(404, "App pipeline trigger not found")
        trigger = triggers[0]
        try:
            payload_bytes = validate_trigger_inputs(trigger, body.payload)
            _verify_input_assets(
                session, project_id, trigger.config["payload_schema"], body.payload, user
            )
            admit_trigger_event(trigger)
            # Two people may use the same client key without sharing a run.
            event_key = hashlib.sha256(str(body.event_id or uuid.uuid4()).encode()).hexdigest()
            event_id = f"app-{actor_id.hex}-{event_key}"
            branch_id = current_project_branch_id()
            if branch_id is None:
                started = start_trigger_event_run(
                    session,
                    project=project,
                    definition=definition,
                    trigger=trigger,
                    event_id=event_id,
                    payload=body.payload,
                    payload_bytes=payload_bytes,
                    actor_id=actor_id,
                )
                run_id, duplicate = started.run_id, started.duplicate
            else:
                run_id, duplicate = start_branch_trigger_event(
                    session,
                    project=project,
                    definition=definition,
                    trigger=trigger,
                    branch_id=branch_id,
                    event_id=event_id,
                    payload=body.payload,
                    payload_bytes=payload_bytes,
                    actor_id=actor_id,
                )
        except TriggerRateLimitedError as exc:
            raise HTTPException(
                429, "Trigger rate limit exceeded", headers={"Retry-After": str(exc.retry_after)}
            ) from exc
        except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
            raise _to_http_error(exc) from exc
        tenant_id = project.tenant_id
        session.commit()
        if not duplicate:
            enqueue_managed_pipeline_advance(
                run_id=run_id,
                actor_id=actor_id,
                tenant_id=tenant_id,
                project_branch_id=branch_id,
            )
        run = _owned_app_run(session, project_id, run_id, user)
        result = _read_run(session, run)
        return result


@router.get("/pipeline-runs/{run_id}", response_model=AppPipelineRunRead)
def get_app_pipeline_run(
    project_id: uuid.UUID, run_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> AppPipelineRunRead:
    with get_session() as session:
        return _read_run(session, _owned_app_run(session, project_id, run_id, user))


@router.post(
    "/pipeline-runs/{run_id}/cancel", response_model=AppPipelineCancelRead, status_code=202
)
def cancel_app_pipeline_run(
    project_id: uuid.UUID, run_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> AppPipelineCancelRead:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="pipeline.run")
        run = _owned_app_run(session, project_id, run_id, user)
        if run.status in _RUN_TERMINAL_STATUSES:
            raise HTTPException(409, "Pipeline run is already finished")
        set_run_cancel_flag(run.id)
        if not is_run_cancel_requested(run.id):
            raise HTTPException(503, "Cancellation could not be recorded; retry")
        enqueue_managed_pipeline_advance(
            run_id=run.id, actor_id=parse_actor(user), tenant_id=run.tenant_id
        )
        return AppPipelineCancelRead(status="cancel_requested")


@router.get("/pipeline-runs", response_model=list[AppPipelineRunRead])
def list_app_pipeline_runs(
    project_id: uuid.UUID,
    active: bool = Query(default=False, description="Only runs that have not finished."),
    limit: int = Query(default=10, ge=1, le=50),
    user: AuthUser = Depends(get_current_user),
) -> list[AppPipelineRunRead]:
    """The caller's own app-trigger runs in this project, newest first.

    An app that reloads mid-run has lost the run id it was polling; this lets it find
    the run again. Only runs this caller started through an approved app trigger, on a
    definition they can still read, are listed.
    """
    with get_session() as session:
        project = _verify_app_run_read(session, project_id, user)
        # Readability is decided before the limit, so hidden runs never take a listed run's place.
        definitions = session.exec(
            select(ManagedPipelineDefinition.id).where(
                ManagedPipelineDefinition.project_id == project_id
            )
        ).all()
        readable = visible_ids(
            session, project_id, AssetKind.WORKFLOW_AUTOMATION, list(definitions)
        )
        if not readable:
            return []
        query = (
            select(ManagedPipelineRun)
            .join(
                ManagedPipelineTrigger,
                col(ManagedPipelineTrigger.id) == col(ManagedPipelineRun.trigger_id),
            )
            .where(
                ManagedPipelineRun.tenant_id == project.tenant_id,
                ManagedPipelineRun.project_id == project_id,
                ManagedPipelineRun.actor_id == parse_actor(user),
                col(ManagedPipelineRun.definition_id).in_(readable),
                app_trigger_clause(),
                branch_scope_clause(ManagedPipelineRun),
            )
            .order_by(col(ManagedPipelineRun.created_at).desc())
            .limit(limit)
        )
        if active:
            query = query.where(col(ManagedPipelineRun.status).not_in(_RUN_TERMINAL_STATUSES))
        return _read_runs(session, list(session.exec(query).all()))
