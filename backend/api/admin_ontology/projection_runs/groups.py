"""Pipeline-border projection group helpers."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.api.admin_ontology.projection_runs.common import (
    elapsed_seconds,
    first_string,
    group_status,
    model_tenant_filter,
    optional_uuid,
)
from backend.api.admin_ontology.projection_runs.contracts import (
    ProjectionRunFilters,
    ProjectionRunGroupAssetRead,
    ProjectionRunGroupCountsRead,
    ProjectionRunGroupRead,
)
from backend.api.admin_ontology.projection_runs.labels import labels_for_refs
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun


def pipeline_border_projection_groups(
    session: Session,
    *,
    filters: ProjectionRunFilters,
    status_filter: str | None,
    limit: int,
) -> list[ProjectionRunGroupRead]:
    if filters.run_id is not None or filters.projector_id:
        return []
    stmt = select(ManagedPipelineRun).order_by(
        col(ManagedPipelineRun.created_at).desc(),
        col(ManagedPipelineRun.id).desc(),
    )
    if filters.project_id is not None:
        stmt = stmt.where(col(ManagedPipelineRun.project_id) == filters.project_id)
    stmt = model_tenant_filter(stmt, ManagedPipelineRun, filters.tenant_id)
    rows = list(session.scalars(stmt.limit(max(limit * 5, limit))).all())

    candidate_runs: list[tuple[ManagedPipelineRun, list[dict[str, Any]]]] = []
    source_refs: set[tuple[str, uuid.UUID]] = set()
    execution_ids: set[uuid.UUID] = set()
    definition_ids: set[uuid.UUID] = set()
    for row in rows:
        border_assets = [
            item
            for item in row.output_assets or []
            if isinstance(item, dict)
            and item.get("role")
            in {"pipeline_border_ontology_dispatch", "pipeline_border_ontology_contract"}
        ]
        if not border_assets:
            continue
        candidate_runs.append((row, border_assets))
        definition_ids.add(row.definition_id)
        for asset in border_assets:
            source_kind = str(asset.get("source_asset_kind") or asset.get("asset_kind") or "")
            source_id = optional_uuid(asset.get("source_asset_id") or asset.get("asset_id"))
            if source_kind and source_id is not None:
                source_refs.add((source_kind, source_id))
            if asset.get("role") == "pipeline_border_ontology_dispatch":
                execution_id = optional_uuid(
                    asset.get("asset_graph_execution_id") or asset.get("asset_id")
                )
                if execution_id is not None:
                    execution_ids.add(execution_id)

    labels = labels_for_refs(session, source_refs)
    executions = (
        {
            row.id: row
            for row in session.scalars(
                select(AssetGraphExecution).where(col(AssetGraphExecution.id).in_(execution_ids))
            ).all()
        }
        if execution_ids
        else {}
    )
    definitions = (
        {
            row.id: row
            for row in session.scalars(
                select(ManagedPipelineDefinition).where(
                    col(ManagedPipelineDefinition.id).in_(definition_ids)
                )
            ).all()
        }
        if definition_ids
        else {}
    )

    groups: list[ProjectionRunGroupRead] = []
    for run, border_assets in candidate_runs:
        children = _group_children(run, border_assets, filters, labels, executions)
        if not children:
            continue
        counts = _group_counts(children)
        status_value = group_status(counts)
        if status_filter and status_value != status_filter:
            continue
        definition = definitions.get(run.definition_id)
        started_at = run.started_at or run.created_at
        completed_at = (
            None
            if status_value == "running"
            else (_group_completed_at(children) or run.completed_at)
        )
        groups.append(
            ProjectionRunGroupRead(
                id=f"pipeline:{run.id}",
                project_id=run.project_id,
                label=(
                    definition.name
                    if definition is not None
                    else f"Pipeline {str(run.definition_id)[:8]}"
                ),
                trigger_kind=f"pipeline:{run.trigger_reason}",
                status=status_value,
                started_at=started_at,
                completed_at=completed_at,
                duration_seconds=elapsed_seconds(started_at, completed_at),
                counts=counts,
                assets=children,
                metadata_json={
                    "managed_pipeline_run_id": str(run.id),
                    "managed_pipeline_definition_id": str(run.definition_id),
                    "definition_version": run.definition_version,
                },
            )
        )
        if len(groups) >= limit:
            break
    return groups


def _group_children(
    run: ManagedPipelineRun,
    border_assets: list[dict[str, Any]],
    filters: ProjectionRunFilters,
    labels: dict[tuple[str, uuid.UUID], str],
    executions: dict[uuid.UUID, AssetGraphExecution],
) -> list[ProjectionRunGroupAssetRead]:
    children: list[ProjectionRunGroupAssetRead] = []
    for asset in border_assets:
        source_kind = str(asset.get("source_asset_kind") or asset.get("asset_kind") or "")
        source_id = optional_uuid(asset.get("source_asset_id") or asset.get("asset_id"))
        if not source_kind or source_id is None:
            continue
        if filters.source_asset_kind and source_kind != filters.source_asset_kind:
            continue
        if filters.source_asset_id is not None and source_id != filters.source_asset_id:
            continue
        execution_id = optional_uuid(asset.get("asset_graph_execution_id") or asset.get("asset_id"))
        execution = executions.get(execution_id) if execution_id is not None else None
        children.append(
            ProjectionRunGroupAssetRead(
                asset_kind=source_kind,
                asset_id=source_id,
                label=labels.get((source_kind, source_id), f"{source_kind} {str(source_id)[:8]}"),
                target_asset_key=(
                    str(asset.get("target_asset_key"))
                    if asset.get("target_asset_key") is not None
                    else None
                ),
                partition_key=(
                    str(asset.get("partition_key"))
                    if asset.get("partition_key") is not None
                    else None
                ),
                execution_id=execution_id,
                **_group_execution_fields(run, asset, execution),
            )
        )
    return children


def _group_execution_fields(
    run: ManagedPipelineRun,
    asset: dict[str, Any],
    execution: AssetGraphExecution | None,
) -> dict[str, Any]:
    if asset.get("role") == "pipeline_border_ontology_contract":
        return {
            "status": "blocked",
            "reason": first_string(asset.get("contract_blockers"))
            or "Ontology contract incomplete",
            "started_at": run.completed_at or run.updated_at,
            "completed_at": run.completed_at,
            "updated_at": run.updated_at,
        }
    status_value = _group_asset_execution_status(execution)
    return {
        "status": status_value,
        "reason": execution.last_error if execution is not None else "Execution row is missing.",
        "started_at": execution.last_started_at if execution is not None else None,
        "completed_at": (
            execution.last_finished_at
            if execution is not None and status_value not in {"queued", "running"}
            else None
        ),
        "updated_at": execution.updated_at if execution is not None else None,
    }


def _group_asset_execution_status(execution: AssetGraphExecution | None) -> str:
    if execution is None:
        return "unknown"
    if execution.status == "succeeded":
        return "completed"
    if execution.status == "dead_letter":
        return "failed"
    if execution.status in {"queued", "running"}:
        return execution.status
    return execution.status


def _group_counts(children: list[ProjectionRunGroupAssetRead]) -> ProjectionRunGroupCountsRead:
    counts = ProjectionRunGroupCountsRead(total_assets=len(children))
    for child in children:
        if child.status == "completed":
            counts.completed += 1
        elif child.status == "failed":
            counts.failed += 1
        elif child.status == "blocked":
            counts.blocked += 1
        elif child.status == "queued":
            counts.queued += 1
        elif child.status == "running":
            counts.running += 1
        else:
            counts.unknown += 1
    return counts


def _group_completed_at(children: list[ProjectionRunGroupAssetRead]) -> datetime | None:
    values = [child.completed_at for child in children if child.completed_at is not None]
    if not values:
        return None
    return max(values)
