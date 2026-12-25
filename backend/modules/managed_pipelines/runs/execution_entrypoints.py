"""Public start/advance/dispatch entrypoints for managed-pipeline runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.dispatch.scheduler as _run_dispatch
import backend.modules.managed_pipelines.dispatch.triggers as _trigger_dispatch
import backend.modules.managed_pipelines.runs.start as _run_start
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.library.destinations import pipeline_destination
from backend.modules.managed_pipelines.dispatch.contracts import ManagedPipelineDispatchSummary


def advance_pipeline_run(
    session: Session,
    *,
    project: Project,
    run_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> ManagedPipelineRun:
    """Advance on one governed connection; outputs land beside the pipeline."""
    from backend.modules.managed_pipelines.runs.execution import _advance_pipeline_run
    from backend.modules.permissions.data_access.record_admission import assert_governed

    assert_governed(session)
    run = session.get(ManagedPipelineRun, run_id)
    if run is None:
        return _advance_pipeline_run(
            session, project=project, run_id=run_id, actor_id=actor_id, now=now
        )
    with pipeline_destination(session, run.project_id, run.definition_id):
        return _advance_pipeline_run(
            session, project=project, run_id=run_id, actor_id=actor_id, now=now
        )


def start_pipeline_run(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    trigger_reason: str,
    actor_id: Optional[uuid.UUID] = None,
    service_identity: Optional[str] = None,
    trigger_id: Optional[uuid.UUID] = None,
    project_branch_id: Optional[uuid.UUID] = None,
    run_key: Optional[str] = None,
    input_fingerprints: Optional[dict[str, Any]] = None,
    target_node_keys: Optional[list[str]] = None,
    start_node_keys: Optional[list[str]] = None,
    include_downstream: bool = False,
    advance_immediately: bool = True,
    now: Optional[datetime] = None,
) -> ManagedPipelineRun:
    # Deferred import: ``advance_pipeline_run`` lives in ``runs.execution``,
    # which imports this module to re-export these entrypoints, so the import
    # is resolved at call time to avoid a circular import at load time.
    import backend.modules.managed_pipelines.runs.execution as _execution

    return _run_start.start_pipeline_run(
        session,
        project=project,
        definition_id=definition_id,
        trigger_reason=trigger_reason,
        advance_pipeline_run_fn=_execution.advance_pipeline_run,
        actor_id=actor_id,
        service_identity=service_identity,
        trigger_id=trigger_id,
        project_branch_id=project_branch_id,
        run_key=run_key,
        input_fingerprints=input_fingerprints,
        target_node_keys=target_node_keys,
        start_node_keys=start_node_keys,
        include_downstream=include_downstream,
        advance_immediately=advance_immediately,
        now=now,
    )


def start_or_reuse_stream_run(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    trigger_id: uuid.UUID,
    **start_kwargs: Any,
) -> tuple[ManagedPipelineRun, bool]:
    import backend.modules.managed_pipelines.runs.execution as _execution

    return _run_start.start_or_reuse_stream_run(
        session,
        project=project,
        definition_id=definition_id,
        trigger_id=trigger_id,
        advance_pipeline_run_fn=_execution.advance_pipeline_run,
        **start_kwargs,
    )


def advance_active_pipeline_runs(
    session: Session,
    *,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> ManagedPipelineDispatchSummary:
    return _run_dispatch.advance_active_pipeline_runs(
        session,
        now=now,
        limit=limit,
    )


def dispatch_due_pipeline_triggers(
    session: Session,
    *,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> ManagedPipelineDispatchSummary:
    return _trigger_dispatch.dispatch_due_pipeline_triggers(
        session,
        start_pipeline_run_fn=start_pipeline_run,
        now=now,
        limit=limit,
    )


def dispatch_pipeline_triggers_for_connector_completion(
    session: Session,
    *,
    connector_id: uuid.UUID,
    job_id: uuid.UUID,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> ManagedPipelineDispatchSummary:
    return _trigger_dispatch.dispatch_pipeline_triggers_for_connector_completion(
        session,
        start_pipeline_run_fn=start_pipeline_run,
        connector_id=connector_id,
        job_id=job_id,
        now=now,
        limit=limit,
    )


def run_managed_pipeline_scheduler_tick(
    session: Session,
    *,
    now: Optional[datetime] = None,
) -> ManagedPipelineDispatchSummary:
    return _run_dispatch.run_managed_pipeline_scheduler_tick(
        session,
        advance_active_pipeline_runs_fn=advance_active_pipeline_runs,
        dispatch_due_pipeline_triggers_fn=dispatch_due_pipeline_triggers,
        now=now,
    )
