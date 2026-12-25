"""Execution/backfill helpers for admin asset registry routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy import String, cast
from sqlmodel import col, select

from backend.api.admin_assets.query_helpers import (
    _partition_scope_model,
    _row_tenant_id,
)
from backend.api.admin_assets.schemas import BackfillPlannedPartition, PartitionRunResultResponse
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.connectors.dynamic_partition_keys import DynamicPartitionKey
from backend.modules.asset_graph import (
    DynamicPartitionsSpec,
    PolicyDecision,
    PolicyPlan,
    StaleReason,
    run_plan,
)
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch.single import enqueue_asset_execution

_QUEUED_DYNAMIC_BACKFILL_STATUS = "queued"
_ONTOLOGY_DYNAMIC_BACKFILL_ASSETS = frozenset(
    {
        "entities",
        "tabular_agent_entities",
        "tabular_ontology",
    }
)
_ONTOLOGY_DYNAMIC_BACKFILL_SOURCE = "manual_ontology_dashboard"


def _execution_dedupe_key(
    asset_key: str,
    partition_key: Optional[str],
    tenant_id: Optional[uuid.UUID],
) -> str:
    branch_id = current_project_branch_id()
    return (
        f"{tenant_id or 'legacy'}\x1f{branch_id or 'main'}\x1f{asset_key}\x1f{partition_key or ''}"
    )


def _record_failed_execution(
    session: Any,
    *,
    asset_key: str,
    partition_key: Optional[str],
    source: str,
    error: Optional[str],
    tenant_id: Optional[uuid.UUID],
) -> None:
    dedupe_key = _execution_dedupe_key(asset_key, partition_key, tenant_id)
    row = session.execute(
        select(AssetGraphExecution).where(col(AssetGraphExecution.dedupe_key) == dedupe_key)
    ).scalar_one_or_none()
    if row is None:
        row = AssetGraphExecution(
            project_branch_id=current_project_branch_id(),
            asset_key=asset_key,
            partition_key=partition_key,
            dedupe_key=dedupe_key,
            source=source,
            tenant_id=tenant_id,
        )
    if row.status == AssetGraphExecutionStatus.DEAD_LETTER:
        return
    row.status = AssetGraphExecutionStatus.QUEUED
    row.source = source
    row.last_error = error
    row.last_finished_at = datetime.now(timezone.utc)
    row.next_attempt_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    session.add(row)


def _record_run_failures(
    session: Any,
    *,
    run: Any,
    source: str,
    partition_key: Optional[str],
    tenant_id: Optional[uuid.UUID],
) -> None:
    for result in run.per_asset:
        if result.status.value != "failed":
            continue
        _record_failed_execution(
            session,
            asset_key=result.key,
            partition_key=partition_key,
            source=source,
            error=result.error,
            tenant_id=tenant_id,
        )


def _validate_dynamic_partition_keys(
    session: Any,
    *,
    spec: DynamicPartitionsSpec,
    keys: list[str],
    project_id: Optional[uuid.UUID],
    tenant_id: Optional[uuid.UUID],
) -> list[str]:
    model = _partition_scope_model(spec)
    valid: list[str] = []
    missing: list[str] = []
    for key in keys:
        row_id: uuid.UUID
        try:
            row_id = uuid.UUID(key)
        except ValueError:
            missing.append(key)
            continue
        registry_row = session.execute(
            select(DynamicPartitionKey.id).where(
                col(DynamicPartitionKey.spec_name) == spec.name,
                col(DynamicPartitionKey.partition_key) == key,
            )
        ).first()
        row = session.get(model, row_id)
        if row is None or (registry_row is None and getattr(row, "deleted_at", None)):
            missing.append(key)
            continue
        if project_id is not None and getattr(row, "project_id", None) != project_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="partition key is outside the requested project scope",
            )
        row_tenant_id = _row_tenant_id(session, row)
        if tenant_id is not None and row_tenant_id is not None and row_tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="partition key is outside the active tenant scope",
            )
        if registry_row is None:
            # A live row whose key was never registered: rows written before
            # their asset registered keys on first use. Register it here, after
            # the scope checks, so the run below can reach it.
            add_partition_key(session, spec, key)
        valid.append(key)
    if missing:
        preview = ", ".join(missing[:3])
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"partition_key not registered or not found: {preview}",
        )
    return valid


def _scoped_dynamic_partition_keys(
    session: Any,
    *,
    spec: DynamicPartitionsSpec,
    requested: Optional[list[str]],
    project_id: Optional[uuid.UUID],
    tenant_id: Optional[uuid.UUID],
    limit: int,
) -> list[str]:
    if requested is not None:
        return _validate_dynamic_partition_keys(
            session,
            spec=spec,
            keys=requested,
            project_id=project_id,
            tenant_id=tenant_id,
        )

    model = _partition_scope_model(spec)
    stmt = (
        select(model.id)
        .join(
            DynamicPartitionKey,
            DynamicPartitionKey.partition_key == cast(getattr(model, "id"), String),  # type: ignore[arg-type]
        )
        .where(col(DynamicPartitionKey.spec_name) == spec.name)
        .order_by(col(model.id).asc())
        .limit(limit)
    )
    if project_id is not None:
        stmt = stmt.where(col(model.project_id) == project_id)
    if tenant_id is not None:
        stmt = stmt.where(col(model.tenant_id) == tenant_id)
    rows = [str(row[0]) for row in session.execute(stmt).all()]
    if tenant_id is not None or project_id is not None:
        return rows

    # In legacy single-scope mode there may be registered keys whose
    # backing rows have since been deleted. Validate the inferred list
    # so the execution path cannot fail later with a less actionable
    # compute error for missing rows.
    return _validate_dynamic_partition_keys(
        session,
        spec=spec,
        keys=rows,
        project_id=project_id,
        tenant_id=tenant_id,
    )


def _cascade_targets(
    graph: Any,
    asset_key: str,
    *,
    partition_spec: Any = None,
) -> list[str]:
    targets = [asset_key]
    eligible = {asset_key}
    for dep_key in graph.downstream(asset_key):
        defn = graph.defs[dep_key]
        if defn.partitions is None:
            continue
        if partition_spec is not None and defn.partitions != partition_spec:
            continue
        parents = graph.deps_of[dep_key]
        if all(parent in eligible for parent in parents):
            targets.append(dep_key)
            eligible.add(dep_key)
    return targets


def _planned_dynamic_backfill(
    *,
    graph: Any,
    asset_key: str,
    partition_keys_for_run: list[str],
    cascade: bool,
) -> list[BackfillPlannedPartition]:
    partition_spec = graph.defs[asset_key].partitions
    targets = (
        _cascade_targets(graph, asset_key, partition_spec=partition_spec)
        if cascade
        else [asset_key]
    )
    planned: list[BackfillPlannedPartition] = []
    for target in targets:
        for partition_key in partition_keys_for_run:
            planned.append(BackfillPlannedPartition(key=target, partition_key=partition_key))
    return planned


def _execute_dynamic_backfill(
    session: Any,
    *,
    graph: Any,
    asset_key: str,
    partition_keys_for_run: list[str],
    cascade: bool,
    tenant_id: Optional[uuid.UUID],
) -> list[PartitionRunResultResponse]:
    partition_spec = graph.defs[asset_key].partitions
    targets = (
        _cascade_targets(graph, asset_key, partition_spec=partition_spec)
        if cascade
        else [asset_key]
    )
    to_materialize = frozenset(targets)
    order = tuple(key for key in graph.topological if key in to_materialize)
    queued_order = tuple(key for key in order if key in _ONTOLOGY_DYNAMIC_BACKFILL_ASSETS)
    synchronous_order = tuple(key for key in order if key not in _ONTOLOGY_DYNAMIC_BACKFILL_ASSETS)
    results: list[PartitionRunResultResponse] = []
    now = datetime.now(timezone.utc)
    for partition_key in partition_keys_for_run:
        for key in queued_order:
            enqueue_asset_execution(
                session,
                key,
                partition_key=partition_key,
                source=_ONTOLOGY_DYNAMIC_BACKFILL_SOURCE,
                tenant_id=tenant_id,
                now=now,
            )
            results.append(
                PartitionRunResultResponse(
                    key=key,
                    partition_key=partition_key,
                    status=_QUEUED_DYNAMIC_BACKFILL_STATUS,
                    duration_ms=0,
                    error=None,
                )
            )
        if not synchronous_order:
            continue
        synchronous_targets = frozenset(synchronous_order)
        partition_map = {key: partition_key for key in synchronous_order}
        plan = PolicyPlan(
            to_materialize=synchronous_targets,
            decisions=tuple(
                PolicyDecision(
                    key=key,
                    reasons=frozenset({StaleReason.NEVER_MATERIALIZED}),
                )
                for key in synchronous_order
            ),
            order=synchronous_order,
        )
        run = run_plan(session, graph, plan, now=now, partition_keys=partition_map)
        for row in run.per_asset:
            results.append(
                PartitionRunResultResponse(
                    key=row.key,
                    partition_key=partition_key,
                    status=row.status.value,
                    duration_ms=row.duration_ms,
                    error=row.error,
                )
            )
    return results


# ---------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------
