"""Run lifecycle routes for managed-pipeline admin APIs."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import literal, tuple_
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import (
    require_project_confined_tenant_capability,
    require_tenant_capability,
)
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
)
from backend.api.managed_pipelines.contracts import (
    _WORKER_ONLY_FINGERPRINT_KEYS,
    DownstreamSweepStatusRead,
    ManagedPipelineRunStartRequest,
)
from backend.api.managed_pipelines.helpers import (
    _filter_run_audience,
    _load_definition_project,
    _load_run_project,
    _run_events_read,
    _run_read,
    _sweep_to_read,
    _sync_backfills_for_run,
    _to_http_error,
)
from backend.api.managed_pipelines.run_live_controls import router as live_controls_router
from backend.api.managed_pipelines.run_output_download_support import ExportRequired
from backend.api.managed_pipelines.run_output_downloads import (
    NODE_OUTPUT_FORMATS,
    download_output_asset,
)
from backend.api.managed_pipelines.run_status_reads import read_run_statuses
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.runs import (
    ManagedPipelineRunEvent,
    ManagedPipelineRunNode,
)
from backend.models.pipelines.schemas import ManagedPipelineRunEventRead, ManagedPipelineRunRead
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    definition_to_parts,
    get_pipeline_run,
    list_pipeline_runs,
    start_or_reuse_stream_run,
    start_pipeline_run,
)
from backend.modules.managed_pipelines.freshness import downstream_sweep_status
from backend.modules.managed_pipelines.runtime.inputs import REPROCESS_ALL_DOCUMENTS_KEY
from backend.modules.managed_pipelines.runtime.snapshot_access import requires_snapshot
from backend.modules.managed_pipelines.test_scenarios import (
    find_test_scenario,
    scenario_run_inputs,
)
from backend.modules.permissions.data_access.export_admission import require_export
from backend.modules.project_branches.service import active_branch
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

router = APIRouter()
router.include_router(live_controls_router)


@router.post(
    "/definitions/{definition_id}/runs",
    response_model=ManagedPipelineRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_run(
    definition_id: uuid.UUID,
    body: ManagedPipelineRunStartRequest | None = None,
    branch_header: uuid.UUID | None = Header(
        default=None,
        alias="X-Lodge-Branch-Id",
    ),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineRunRead:
    """Start a manual managed-pipeline run and queue worker-backed advancement."""

    actor_id = parse_actor(user)
    body = body or ManagedPipelineRunStartRequest()
    forbidden_keys = sorted(_WORKER_ONLY_FINGERPRINT_KEYS & set(body.input_fingerprints))
    if forbidden_keys:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"input_fingerprints contains worker-only keys: {forbidden_keys}",
        )
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        project_branch_id = branch_header
        if project_branch_id is not None:
            branch = active_branch(
                session,
                project=project,
                branch_id=project_branch_id,
            )
            if branch is None:
                raise HTTPException(
                    status_code=404,
                    detail="active project branch not found",
                )
        trigger_id: uuid.UUID | None = None
        trigger_reason = "manual"
        input_fingerprints = dict(body.input_fingerprints)
        if body.reprocess_all_documents:
            input_fingerprints[REPROCESS_ALL_DOCUMENTS_KEY] = True
        scenario: dict[str, Any] | None = None
        if body.test_case_id:
            scenario = find_test_scenario(definition.test_scenarios, body.test_case_id)
            if scenario is None:
                raise HTTPException(status_code=404, detail="pipeline test scenario not found")
        _nodes, triggers = definition_to_parts(session, definition)
        if body.trigger_key:
            trigger = next(
                (row for row in triggers if row.trigger_key == body.trigger_key and row.enabled),
                None,
            )
            if trigger is None:
                raise HTTPException(status_code=404, detail="pipeline trigger not found")
            if trigger.trigger_type not in {"manual", "stream"}:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="runs can only target manual or stream triggers",
                )
            trigger_id = trigger.id
            trigger_reason = trigger.trigger_type
        if scenario is not None:
            # An explicitly requested trigger wins, so it is not offered as a
            # webhook-binding candidate.
            candidates = [] if body.trigger_key else triggers
            input_fingerprints, scenario_trigger_id, scenario_trigger_reason = scenario_run_inputs(
                scenario, candidates, base_fingerprints=input_fingerprints
            )
            if scenario_trigger_id is not None:
                trigger_id = scenario_trigger_id
                trigger_reason = scenario_trigger_reason or trigger_reason
        start_kwargs: dict[str, Any] = {
            "project_branch_id": project_branch_id,
            "actor_id": actor_id,
            "run_key": body.run_key,
            "input_fingerprints": input_fingerprints,
            "target_node_keys": body.target_node_keys,
            "include_downstream": body.include_downstream,
            "start_node_keys": body.start_node_keys,
        }
        try:
            if (
                trigger_id is not None
                and trigger_reason == ManagedPipelineTriggerType.STREAM.value
                and scenario is None
            ):
                # A live stream is one long-lived run per trigger: starting it
                # again returns the open run instead of queueing a duplicate.
                # A test case carries its own inputs, so it always starts fresh.
                run, created = start_or_reuse_stream_run(
                    session,
                    project=project,
                    definition_id=definition.id,
                    trigger_id=trigger_id,
                    **start_kwargs,
                )
            else:
                run = start_pipeline_run(
                    session,
                    project=project,
                    definition_id=definition.id,
                    trigger_id=trigger_id,
                    trigger_reason=trigger_reason,
                    advance_immediately=False,
                    **start_kwargs,
                )
                created = True
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        run_id, tenant_id = run.id, run.tenant_id
        session.commit()
        with selected_branch_scope(project_branch_id):
            if created:
                enqueue_managed_pipeline_advance(
                    run_id=run_id,
                    actor_id=actor_id,
                    tenant_id=tenant_id,
                    project_branch_id=project_branch_id,
                )
            session.refresh(run)
            read = _run_read(session, run, include_unavailable=True)
        return read


@router.get("/runs", response_model=list[ManagedPipelineRunRead])
def list_runs(
    project_id: Optional[uuid.UUID] = Query(default=None),
    definition_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    include_details: bool = Query(default=True),
    branch_header: uuid.UUID | None = Header(
        default=None,
        alias="X-Lodge-Branch-Id",
    ),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> list[ManagedPipelineRunRead]:
    """List run records in the selected environment.

    Run history is an exact branch namespace. Main and sibling branches never
    expose one another's execution state.
    """

    with get_session() as session:
        if project_id is None:
            if definition_id is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="project_id or definition_id is required",
                )
            project, _definition = _load_definition_project(session, definition_id, user)
        else:
            project = verify_project_access(session, project_id, user, capability="pipeline.read")
        if definition_id is not None and project_id is not None:
            definition_project, _definition = _load_definition_project(session, definition_id, user)
            if definition_project.id != project.id:
                raise HTTPException(status_code=404, detail="pipeline definition not found")
        if (
            branch_header is not None
            and active_branch(
                session,
                project=project,
                branch_id=branch_header,
            )
            is None
        ):
            raise HTTPException(
                status_code=404,
                detail="active project branch not found",
            )
        runs = list_pipeline_runs(
            session,
            project=project,
            definition_id=definition_id,
            project_branch_id=branch_header,
            filter_by_environment=True,
            limit=limit,
        )
        runs = _filter_run_audience(session, project, runs, user)
        if not include_details:
            return read_run_statuses(session, project, runs)
        return [_run_read(session, run, include_unavailable=True) for run in runs]


@router.get("/runs/{run_id}", response_model=ManagedPipelineRunRead)
def get_run(
    run_id: uuid.UUID,
    include_unavailable: bool = Query(default=False),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineRunRead:
    """Read one managed-pipeline run record."""

    with get_session() as session:
        project, _stored_run = _load_run_project(session, run_id, user)
        try:
            scoped_run = get_pipeline_run(session, project=project, run_id=run_id)
        except ManagedPipelineNotFoundError as exc:
            raise _to_http_error(exc) from exc
        return _run_read(session, scoped_run, include_unavailable=include_unavailable)


@router.get("/runs/{run_id}/nodes/{node_key}/outputs/{output_index}/download")
def download_run_node_output(
    run_id: uuid.UUID,
    node_key: str,
    output_index: int,
    format: str = Query(default="original"),
    inline: bool = Query(default=False),
    columns: list[str] | None = Query(
        default=None,
        description=(
            "Table outputs only: export exactly these columns. Without it, every "
            "readable column is exported, and a column the caller may not export "
            "refuses the download instead of being left out."
        ),
    ),
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> Response:
    """Download one node output in the best available representation.

    Outputs are exported from their governed Lodge asset or persisted run manifest.
    ``inline=true`` views a safe media type and needs read access. Every other
    response is a download: run records follow their pipeline's access
    boundary, so it requires export on the pipeline, and a materialized output
    also requires export on its own asset.
    """

    requested_format = format.strip().lower()
    if requested_format not in NODE_OUTPUT_FORMATS:
        raise HTTPException(status_code=400, detail="Unsupported output format")
    if output_index < 0:
        raise HTTPException(status_code=404, detail="Output not found")
    with get_session() as session:
        project, stored_run = _load_run_project(session, run_id, user)
        verify_project_export_controls(
            session,
            project.id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        run_node = session.exec(
            select(ManagedPipelineRunNode)
            .where(ManagedPipelineRunNode.run_id == run_id)
            .where(ManagedPipelineRunNode.node_key == node_key)
        ).one_or_none()
        if run_node is None or run_node.project_id != project.id:
            raise HTTPException(status_code=404, detail="run node not found")
        try:
            output = run_node.output_assets[output_index]
        except IndexError as exc:
            raise HTTPException(status_code=404, detail="Output not found") from exc
        if not isinstance(output, dict):
            raise HTTPException(status_code=404, detail="Output not found")

        def export_receipt():
            return require_export(
                session, project.id, AssetKind.WORKFLOW_AUTOMATION, stored_run.definition_id
            )

        def deliver(receipt):
            if requires_snapshot(output):
                from backend.modules.managed_pipelines.runtime.snapshot_access import (
                    require_output_snapshot,
                )

                try:
                    require_output_snapshot(
                        session,
                        run_node,
                        output,
                        operation="read" if inline and receipt is None else "export",
                    )
                except ManagedPipelineValidationError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc
            return download_output_asset(
                session,
                project_id=project.id,
                output=output,
                requested_format=requested_format,
                user=user,
                columns=columns,
                inline=inline,
                receipt=receipt,
            )

        # Viewing inline is a read; anything else is a download, which needs
        # export on the run's pipeline and on the output itself.
        if not inline:
            return deliver(export_receipt())
        try:
            return deliver(None)
        except ExportRequired:
            return deliver(export_receipt())


@router.post(
    "/runs/{run_id}/advance",
    response_model=ManagedPipelineRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def advance_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineRunRead:
    """Queue worker-backed advancement for a running managed-pipeline run."""

    actor_id = parse_actor(user)
    with get_session() as session:
        project, _stored_run = _load_run_project(session, run_id, user)
        try:
            run = get_pipeline_run(session, project=project, run_id=run_id)
            _sync_backfills_for_run(session, run)
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        session.refresh(run)
        enqueue_managed_pipeline_advance(run_id=run.id, actor_id=actor_id, tenant_id=run.tenant_id)
        return _run_read(session, run, include_unavailable=True)


# ---------------------------------------------------------------------------
# Live streaming + cancel + downstream-freshness for the Pipelines UX
# ---------------------------------------------------------------------------


@router.get(
    "/runs/{run_id}/downstream-freshness",
    response_model=list[DownstreamSweepStatusRead],
)
def get_downstream_freshness(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> list[DownstreamSweepStatusRead]:
    """Return up-to-date status of the three downstream sweeps for this run.

    Two sweeps (chunk+embed, vector index) live inside
    ``IngestionPipeline.process_file`` and are inherent to the run; the
    third (OpenSearch) is a separate scheduled task. The Pipelines UX
    renders these as a row of cards below the DAG; the response shape
    is sized for that.
    """
    with get_session() as session:
        _project, run = _load_run_project(session, run_id, user)
        sweeps = downstream_sweep_status(session, run)
        return [_sweep_to_read(sweep) for sweep in sweeps]


@router.get(
    "/runs/{run_id}/events",
    response_model=list[ManagedPipelineRunEventRead],
)
def list_pipeline_run_events(
    run_id: uuid.UUID,
    limit: int = Query(default=500, ge=1, le=2000),
    before: Optional[uuid.UUID] = Query(
        default=None,
        description="Return the events just before this event id, to page back through a run.",
    ),
    node_key: Optional[str] = Query(
        default=None,
        max_length=128,
        description=(
            "Only return events for this step, so a busy step cannot crowd another off the page."
        ),
    ),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> list[ManagedPipelineRunEventRead]:
    """Return a run's newest persisted events, oldest first.

    A long sync writes a progress event every few seconds, so a run can hold
    far more events than one page. The page is the newest ``limit`` events
    (max 2000), so the log always reaches the run's current state. Pass the
    oldest returned event's id as ``before`` to read the page before it, and
    ``node_key`` to read one step's events.
    """
    with get_session() as session:
        _project, run = _load_run_project(session, run_id, user)
        read = _run_read(session, run)
        query = select(ManagedPipelineRunEvent).where(ManagedPipelineRunEvent.run_id == run_id)
        if node_key is not None:
            query = query.where(ManagedPipelineRunEvent.node_key == node_key)
        if before is not None:
            anchor = session.exec(
                select(ManagedPipelineRunEvent)
                .where(ManagedPipelineRunEvent.run_id == run_id)
                .where(ManagedPipelineRunEvent.id == before)
            ).first()
            if anchor is None:
                raise HTTPException(status_code=404, detail="Run event not found")
            # The plain upper bound lets the (run_id, emitted_at) index range
            # scan; the row comparison breaks ties between same-instant events.
            query = query.where(
                col(ManagedPipelineRunEvent.emitted_at) <= anchor.emitted_at,
                tuple_(
                    col(ManagedPipelineRunEvent.emitted_at),
                    col(ManagedPipelineRunEvent.id),
                )
                < tuple_(literal(anchor.emitted_at), literal(anchor.id)),
            )
        newest_first = session.exec(
            query.order_by(
                col(ManagedPipelineRunEvent.emitted_at).desc(),
                col(ManagedPipelineRunEvent.id).desc(),
            ).limit(limit)
        ).all()
        rows = list(reversed(newest_first))
        return _run_events_read(read, rows)
