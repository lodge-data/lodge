"""Run a connection's sync again through the pipeline step that syncs it."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.connector_pipelines.repository import (
    connector_sync_steps,
    definitions_syncing,
)
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError

#: Worker-only run input: connector settings a replay reuses, by step key.
REPLAY_CONNECTOR_CONFIG_KEY = "replay_connector_config"


@dataclass(frozen=True)
class PipelineStep:
    """A pipeline step that syncs a connection."""

    definition_id: uuid.UUID
    node_key: str


def job_pipeline_step(session: Session, job: IngestionJob) -> PipelineStep:
    """The step that ran ``job``, checked against the pipeline as it is now.

    A job from before the step columns existed names its run and step in the
    dispatch context it saved. A job naming neither falls back to the one
    pipeline that syncs the connection. Anything else is a conflict with the
    reason.
    """
    if job.connector_id is None:
        raise ManagedPipelineConflictError("This job did not sync a connection.")
    run_id, node_key = recorded_step(job)
    if run_id is None or node_key is None:
        project = session.get(Project, job.project_id)
        if project is None:
            raise ManagedPipelineConflictError("The job's project no longer exists.")
        return only_pipeline_step(session, project=project, connector_id=job.connector_id)
    run = session.get(ManagedPipelineRun, run_id)
    if run is None or run.project_id != job.project_id:
        raise ManagedPipelineConflictError(
            "The pipeline run that started this sync no longer exists. Run a pipeline "
            "that uses this connection instead."
        )
    steps = connector_sync_steps(
        session, definition_id=run.definition_id, connector_id=job.connector_id
    )
    if node_key not in steps:
        raise ManagedPipelineConflictError(
            f"Step {node_key!r} no longer syncs this connection in its pipeline. "
            "Run a pipeline that uses this connection instead."
        )
    return PipelineStep(definition_id=run.definition_id, node_key=node_key)


def recorded_step(job: IngestionJob) -> tuple[uuid.UUID | None, str | None]:
    """The run and step a job recorded, from its columns or its saved dispatch context."""
    if job.pipeline_run_id is not None and job.pipeline_node_key:
        return job.pipeline_run_id, job.pipeline_node_key
    context = (job.result_details or {}).get("dispatch_context")
    if not isinstance(context, dict) or context.get("source") != "managed_pipeline":
        return None, None
    node_key = context.get("pipeline_node_key")
    try:
        run_id = uuid.UUID(str(context.get("pipeline_run_id")))
    except ValueError:
        return None, None
    if not isinstance(node_key, str) or not node_key:
        return None, None
    return run_id, node_key


def only_pipeline_step(
    session: Session, *, project: Project, connector_id: uuid.UUID
) -> PipelineStep:
    """The sync step of the one pipeline that syncs the connection."""
    definitions = definitions_syncing(session, project=project, connector_id=connector_id)
    if not definitions:
        raise ManagedPipelineConflictError("No pipeline uses this connection.")
    if len(definitions) > 1:
        raise ManagedPipelineConflictError(
            "Several pipelines use this connection and this sync names none of them. "
            "Run the pipeline you want."
        )
    steps = connector_sync_steps(
        session, definition_id=definitions[0].id, connector_id=connector_id
    )
    return PipelineStep(definition_id=definitions[0].id, node_key=steps[0])


def rerun_pipeline_step(
    session: Session,
    *,
    project: Project,
    step: PipelineStep,
    actor_id: uuid.UUID | None,
    run_key: str,
    connector_config: dict[str, Any] | None = None,
) -> ManagedPipelineRun:
    """Start a manual run of the step's pipeline from that step, and every step after it.

    ``connector_config`` replaces the step's connector settings for this run
    only. The run is offered to the worker when the caller's transaction commits.
    """
    from backend.modules.managed_pipelines import start_pipeline_run

    run = start_pipeline_run(
        session,
        project=project,
        definition_id=step.definition_id,
        actor_id=actor_id,
        trigger_reason="manual",
        run_key=run_key,
        input_fingerprints=(
            {REPLAY_CONNECTOR_CONFIG_KEY: {step.node_key: connector_config}}
            if connector_config
            else None
        ),
        start_node_keys=[step.node_key],
        include_downstream=True,
        advance_immediately=False,
    )
    queue_pipeline_advance(session, run)
    return run


__all__ = [
    "REPLAY_CONNECTOR_CONFIG_KEY",
    "PipelineStep",
    "job_pipeline_step",
    "recorded_step",
    "only_pipeline_step",
    "rerun_pipeline_step",
]
