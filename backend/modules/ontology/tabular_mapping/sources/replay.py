"""Replay connector-backed tabular sources with missing source snapshots.

A replay reloads a connection's data the only way data enters Lodge: by
running the pipeline step that syncs it. It reruns the step that produced the
connection's latest good sync, or the one pipeline that syncs the connection
when no sync names its step.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import set_current_tenant_id
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines.connector_pipelines.reruns import (
    PipelineStep,
    job_pipeline_step,
    only_pipeline_step,
    recorded_step,
    rerun_pipeline_step,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.tabular_mapping.sources.health import datatable_source_health
from backend.modules.ontology.tabular_mapping.sources.mapping_scope import (
    source_repair_mapping_rows,
)

REPLAY_CONTEXT_SOURCE = "ontology_tabular_source_replay"


def plan_project_tabular_source_replays(
    session: Session,
    *,
    project: Project,
    max_details: int = 100,
) -> dict[str, Any]:
    """Return connector replay groups for repairable unreadable/degraded mappings."""

    set_current_tenant_id(project.tenant_id)
    backend = get_object_storage()
    grouped: dict[uuid.UUID | None, dict[str, Any]] = {}
    scanned = 0

    for mapping, datatable in source_repair_mapping_rows(
        session,
        project=project,
        include_deactivated_unreadable=True,
    ):
        health = datatable_source_health(session, datatable=datatable, backend=backend)
        if health["status"] not in {"unreadable", "degraded"}:
            continue
        scanned += 1
        connector_id = datatable.connector_config_id
        group = grouped.setdefault(
            connector_id,
            {
                "connector_id": str(connector_id) if connector_id else None,
                "connector_type": None,
                "connector_name": None,
                "connector_status": None,
                "target_count": 0,
                "source_paths": [],
                "target_row_counts": {},
                "targets": [],
                "replayable": False,
                "reason": "source has no connector_config_id",
                "latest_job_id": None,
                "latest_job_completed_at": None,
                "pipeline_definition_id": None,
                "pipeline_node_key": None,
                "pipeline_source": None,
                "config_overrides": None,
            },
        )
        group["target_count"] += 1
        group["target_row_counts"][str(datatable.id)] = int(datatable.row_count or 0)
        if datatable.source_path and datatable.source_path not in group["source_paths"]:
            group["source_paths"].append(datatable.source_path)
        if len(group["targets"]) < max_details:
            group["targets"].append(_target_detail(mapping, datatable, health))

    for connector_id, group in grouped.items():
        if connector_id is None:
            continue
        connector = session.get(ConnectorConfig, connector_id)
        if connector is None or connector.project_id != project.id:
            group["reason"] = "connector_config_id is missing or outside project"
            continue
        group["connector_type"] = connector.connector_type
        group["connector_name"] = connector.display_name
        group["connector_status"] = connector.status
        if connector.status == "disconnected":
            group["reason"] = "connector is disconnected"
            continue

        latest_job = _latest_completed_connector_job(
            session,
            connector_id=connector.id,
            target_row_counts=group["target_row_counts"],
        )
        if latest_job is not None:
            group["latest_job_id"] = str(latest_job.id)
            group["latest_job_completed_at"] = _dt(latest_job.completed_at)
        step, source, reason = _replay_step(session, project, connector, latest_job)
        if step is None:
            group["reason"] = reason
            continue
        group["pipeline_definition_id"] = str(step.definition_id)
        group["pipeline_node_key"] = step.node_key
        group["pipeline_source"] = source
        # Rebuild the tables as the sync that produced them configured it.
        group["config_overrides"] = _job_config_overrides(latest_job)
        group["replayable"] = True
        group["reason"] = "replay will rerun the pipeline step that syncs these sources"

    groups = list(grouped.values())
    groups.sort(key=lambda item: (str(item.get("connector_type") or ""), str(item["connector_id"])))
    replayable = [group for group in groups if group["replayable"]]
    return {
        "active_problem_sources_scanned": scanned,
        "problem_mappings": sum(int(group["target_count"]) for group in groups),
        "replayable_connectors": len(replayable),
        "blocked_connectors": len(groups) - len(replayable),
        "groups": groups,
    }


def dispatch_project_tabular_source_replays(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    max_details: int = 100,
) -> dict[str, Any]:
    """Start one pipeline run per replayable connection, from the step that syncs it."""

    plan = plan_project_tabular_source_replays(
        session,
        project=project,
        max_details=max_details,
    )
    dispatched: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for group in plan["groups"]:
        if not group["replayable"]:
            skipped.append(_skip_group(group, group["reason"]))
            continue
        step = PipelineStep(
            definition_id=uuid.UUID(group["pipeline_definition_id"]),
            node_key=group["pipeline_node_key"],
        )
        try:
            run = rerun_pipeline_step(
                session,
                project=project,
                step=step,
                actor_id=actor_id or project.owner_id,
                run_key=f"{REPLAY_CONTEXT_SOURCE}:{group['connector_id']}:{uuid.uuid4()}",
                connector_config=group.get("config_overrides"),
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineNotFoundError,
            ManagedPipelineValidationError,
        ) as exc:
            session.rollback()
            skipped.append(_skip_group(group, str(exc)))
            continue
        session.commit()
        dispatched.append(
            {
                "connector_id": group["connector_id"],
                "connector_type": group["connector_type"],
                "pipeline_run_id": str(run.id),
                "pipeline_definition_id": group["pipeline_definition_id"],
                "pipeline_node_key": group["pipeline_node_key"],
                "target_count": group["target_count"],
                "source_paths": group["source_paths"],
            }
        )

    return {
        **plan,
        "dispatched_connectors": len(dispatched),
        "dispatched": dispatched,
        "skipped": skipped,
    }


def _replay_step(
    session: Session,
    project: Project,
    connector: ConnectorConfig,
    latest_job: IngestionJob | None,
) -> tuple[PipelineStep | None, str | None, str]:
    """The pipeline step a replay reruns, where it came from, and why there is none."""
    if latest_job is not None and recorded_step(latest_job)[0] is not None:
        try:
            return job_pipeline_step(session, latest_job), "latest_completed_connector_job", ""
        except ManagedPipelineConflictError:
            pass
    try:
        step = only_pipeline_step(session, project=project, connector_id=connector.id)
    except ManagedPipelineConflictError as exc:
        return None, None, str(exc)
    return step, "only_pipeline_using_connection", ""


def _job_config_overrides(job: IngestionJob | None) -> dict[str, Any] | None:
    if job is None or not isinstance(job.result_details, dict):
        return None
    overrides = job.result_details.get("connector_config_overrides")
    return dict(overrides) if isinstance(overrides, dict) and overrides else None


def _latest_completed_connector_job(
    session: Session,
    *,
    connector_id: uuid.UUID,
    target_row_counts: dict[str, int] | None = None,
) -> IngestionJob | None:
    stmt = (
        select(IngestionJob)
        .where(col(IngestionJob.connector_id) == connector_id)
        .where(col(IngestionJob.status) == "complete")
        .order_by(
            col(IngestionJob.completed_at).desc(),
            col(IngestionJob.started_at).desc(),
            col(IngestionJob.created_at).desc(),
            col(IngestionJob.id).desc(),
        )
    )
    jobs = session.exec(stmt).all()
    if target_row_counts:
        for job in jobs:
            if _job_materialized_target_rows(job, target_row_counts):
                return job
    return jobs[0] if jobs else None


def _job_materialized_target_rows(
    job: IngestionJob,
    target_row_counts: dict[str, int],
) -> bool:
    if not isinstance(job.result_details, dict):
        return False
    for table in _iter_result_tables(job.result_details):
        raw_id = table.get("id")
        if raw_id is None:
            continue
        expected_rows = target_row_counts.get(str(raw_id))
        if expected_rows is None:
            continue
        try:
            actual_rows = int(table.get("rows") or 0)
        except (TypeError, ValueError):
            continue
        if actual_rows == expected_rows:
            return True
    return False


def _iter_result_tables(value: Any) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if isinstance(value.get("id"), str) and "rows" in value:
            tables.append(value)
        for child in value.values():
            tables.extend(_iter_result_tables(child))
    elif isinstance(value, list):
        for child in value:
            tables.extend(_iter_result_tables(child))
    return tables


def _skip_group(group: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "connector_id": group.get("connector_id"),
        "connector_type": group.get("connector_type"),
        "target_count": group.get("target_count"),
        "source_paths": group.get("source_paths") or [],
        "reason": reason,
    }


def _target_detail(
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    health: dict[str, Any],
) -> dict[str, Any]:
    return {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "mapping_name": mapping.name,
        "datatable_name": datatable.display_name,
        "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
        "source_path": datatable.source_path,
        "status": health["status"],
        "reason": health.get("reason"),
    }


def _dt(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


__all__ = [
    "REPLAY_CONTEXT_SOURCE",
    "dispatch_project_tabular_source_replays",
    "plan_project_tabular_source_replays",
]
