"""Registry, policy, partition, and materialization routes for admin assets."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlmodel import col, select

from backend.api.admin_assets.query_helpers import (
    _KEY_TO_LINEAGE_KIND,
    _describe_partitions,
    _policy_read,
    _safe_asset_key_preview,
    _stale_downstream_count,
    _utc_dt,
)
from backend.api.admin_assets.schemas import (
    AssetGraphOpsDashboardResponse,
    AssetListResponse,
    AssetRow,
    MaterializationRow,
    MaterializationsResponse,
    PartitionKeysResponse,
)
from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.assets.materialization_policies import (
    AssetMaterializationPolicy,
    AssetMaterializationPolicyRead,
    AssetMaterializationPolicyUpdate,
)
from backend.models.assets.materializations import AssetMaterialization
from backend.modules.asset_graph import (
    AssetNotFoundError,
    DynamicPartitionsSpec,
    all_assets,
    get_asset,
)
from backend.modules.asset_graph.assets import ensure_asset_registrations
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICIES
from backend.modules.asset_graph.core.dynamic_partitions import count_partition_keys

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get(
    "/assets",
    response_model=AssetListResponse,
    status_code=status.HTTP_200_OK,
)
def list_registered_assets(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetListResponse:
    """Enumerate every registered @asset.

    Reads the in-process registry, so the response reflects the
    assets the calling process imported at startup — the worker
    + api both import ``backend.modules.asset_graph.assets``, so
    they see the same set today.
    """
    ensure_asset_registrations()
    definitions = all_assets()
    keys = [defn.key for defn in definitions]
    with get_session() as session:
        policy_rows = {
            row.asset_key: row
            for row in session.execute(
                select(AssetMaterializationPolicy).where(
                    col(AssetMaterializationPolicy.asset_key).in_(keys)
                )
            )
            .scalars()
            .all()
        }
    rows = []
    for defn in definitions:
        rows.append(
            AssetRow(
                key=defn.key,
                description=defn.description,
                group=defn.group,
                deps=sorted(defn.deps),
                partitions=_describe_partitions(defn.partitions),
                policy=_policy_read(
                    asset_key=defn.key,
                    default_sla=defn.freshness_sla,
                    row=policy_rows.get(defn.key),
                ),
            )
        )
    return AssetListResponse(assets=rows)


@router.get(
    "/assets/ops-dashboard",
    response_model=AssetGraphOpsDashboardResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_graph_ops_dashboard(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetGraphOpsDashboardResponse:
    """Aggregate the asset graph signals operators scan first."""
    tenant_id = get_tenant_id()
    now = datetime.now(timezone.utc)
    definitions = all_assets()
    backfill_capable = [defn for defn in definitions if defn.partitions is not None]

    with get_session() as session:
        latest_stmt = select(func.max(AssetMaterialization.emitted_at))
        if tenant_id is None:
            latest_stmt = latest_stmt.where(col(AssetMaterialization.tenant_id).is_(None))
        else:
            latest_stmt = latest_stmt.where(col(AssetMaterialization.tenant_id) == tenant_id)
        latest_materialized_at = session.execute(latest_stmt).scalar_one()

        dynamic_partition_key_count = sum(
            count_partition_keys(session, defn.partitions)
            for defn in backfill_capable
            if isinstance(defn.partitions, DynamicPartitionsSpec)
        )
        stale_node_count = _stale_downstream_count(session, tenant_id=tenant_id)

        execution_stmt = select(
            AssetGraphExecution.status,
            func.count(),
        ).group_by(AssetGraphExecution.status)
        if tenant_id is None:
            execution_stmt = execution_stmt.where(col(AssetGraphExecution.tenant_id).is_(None))
        else:
            execution_stmt = execution_stmt.where(col(AssetGraphExecution.tenant_id) == tenant_id)
        execution_counts = {
            status_name: count for status_name, count in session.execute(execution_stmt).all()
        }

    lag_seconds: Optional[int] = None
    if latest_materialized_at is not None:
        lag_seconds = max(0, int((now - _utc_dt(latest_materialized_at)).total_seconds()))

    return AssetGraphOpsDashboardResponse(
        generated_at=now,
        asset_count=len(definitions),
        dependency_edge_count=sum(len(defn.deps) for defn in definitions),
        backfill_capable_asset_count=len(backfill_capable),
        dynamic_partition_key_count=dynamic_partition_key_count,
        latest_materialized_at=latest_materialized_at,
        materialization_lag_seconds=lag_seconds,
        stale_node_count=stale_node_count,
        queued_execution_count=execution_counts.get(AssetGraphExecutionStatus.QUEUED, 0),
        running_execution_count=execution_counts.get(AssetGraphExecutionStatus.RUNNING, 0),
        dead_letter_execution_count=execution_counts.get(AssetGraphExecutionStatus.DEAD_LETTER, 0),
        succeeded_execution_count=execution_counts.get(AssetGraphExecutionStatus.SUCCEEDED, 0),
    )


@router.patch(
    "/assets/{asset_key}/policy",
    response_model=AssetMaterializationPolicyRead,
    status_code=status.HTTP_200_OK,
)
def update_asset_policy(
    asset_key: str,
    body: AssetMaterializationPolicyUpdate,
    admin: AuthUser = Depends(require_system_admin),
) -> AssetMaterializationPolicyRead:
    """Update the editable auto-materialization policy for one asset.

    ``AssetMaterializationPolicy`` is a single global row per asset key
    (no tenant column); a tenant admin must not be able to change
    deployment-wide auto-materialization behavior, so this is
    system-admin only.
    """
    try:
        defn = get_asset(asset_key)
    except AssetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"asset {_safe_asset_key_preview(asset_key)!r} not registered",
        ) from exc

    try:
        actor_id = uuid.UUID(admin.user_id)
    except ValueError:
        actor_id = None

    with get_session() as session:
        row = session.execute(
            select(AssetMaterializationPolicy).where(
                col(AssetMaterializationPolicy.asset_key) == asset_key
            )
        ).scalar_one_or_none()
        created = False
        if row is None:
            row = AssetMaterializationPolicy(
                asset_key=asset_key,
                created_by=actor_id,
                updated_by=actor_id,
            )
            created = True

        fields_set: set[str] = getattr(body, "model_fields_set", set())
        if "enabled" in fields_set and body.enabled is not None:
            row.enabled = body.enabled
        if "freshness_sla_minutes" in fields_set:
            row.freshness_sla_minutes = body.freshness_sla_minutes
        if "downstream_policy" in fields_set:
            if body.downstream_policy is None:
                row.downstream_policy = None
            elif body.downstream_policy not in DOWNSTREAM_POLICIES:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"downstream_policy must be one of: {sorted(DOWNSTREAM_POLICIES)}",
                )
            else:
                row.downstream_policy = body.downstream_policy
        row.updated_by = actor_id
        session.add(row)
        record_event(
            session=session,
            event_type="admin.asset.policy.update",
            actor=admin,
            outcome="success",
            target_type="asset",
            target_id=asset_key,
            details={
                "created": created,
                "enabled": row.enabled,
                "freshness_sla_minutes": row.freshness_sla_minutes,
                "downstream_policy": row.downstream_policy,
            },
        )
        session.commit()
        session.refresh(row)

    return _policy_read(asset_key=asset_key, default_sla=defn.freshness_sla, row=row)


@router.get(
    "/assets/{asset_key}/partitions",
    response_model=PartitionKeysResponse,
    status_code=status.HTTP_200_OK,
)
def list_partition_keys(
    asset_key: str,
    limit: int = Query(200, ge=1, le=1000),
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> PartitionKeysResponse:
    """Enumerate known partition keys for one asset.

    For a dynamic-partitioned asset, returns up to ``limit`` keys
    persisted in ``dynamic_partition_keys`` for the asset's
    dimension along with a ``total_count`` and ``truncated`` flag
    so the UI can render "showing N of M". For an unpartitioned or
    static-partitioned asset, returns an empty list + the
    ``partition_kind`` so the UI can render the right message.

    The cap exists because a fanout dimension (one key per
    document on a large corpus) could otherwise materialize
    arbitrarily many rows into one response payload.
    """
    ensure_asset_registrations()
    try:
        defn = get_asset(asset_key)
    except AssetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"asset {_safe_asset_key_preview(asset_key)!r} not registered",
        ) from exc

    shape = _describe_partitions(defn.partitions)
    if not isinstance(defn.partitions, DynamicPartitionsSpec):
        return PartitionKeysResponse(
            asset_key=asset_key,
            dimension=shape.name,
            partition_kind=shape.kind,
            keys=[],
            total_count=0,
            truncated=False,
        )

    with get_session() as session:
        # Tenant-scoped admins only enumerate partition keys whose
        # backing row is in their tenant; a system admin (no ambient
        # tenant) sees all. This keeps another tenant's document /
        # datatable / mapping ids out of the response.
        from backend.api.admin_assets.execution_helpers import (
            _scoped_dynamic_partition_keys,
        )

        tenant_id = get_tenant_id()
        keys = _scoped_dynamic_partition_keys(
            session,
            spec=defn.partitions,
            requested=None,
            project_id=None,
            tenant_id=tenant_id,
            limit=limit,
        )
        if tenant_id is None:
            total = count_partition_keys(session, defn.partitions)
        else:
            # Bounded scoped count: fetch up to limit+1 keys to report an
            # accurate "showing N of M" without a second scoped query path.
            total = len(
                _scoped_dynamic_partition_keys(
                    session,
                    spec=defn.partitions,
                    requested=None,
                    project_id=None,
                    tenant_id=tenant_id,
                    limit=limit + 1,
                )
            )

    return PartitionKeysResponse(
        asset_key=asset_key,
        dimension=defn.partitions.name,
        partition_kind="dynamic",
        keys=list(keys),
        total_count=total,
        truncated=len(keys) < total,
    )


@router.get(
    "/assets/{asset_key}/materializations",
    response_model=MaterializationsResponse,
    status_code=status.HTTP_200_OK,
)
def list_materializations(
    asset_key: str,
    limit: int = Query(50, ge=1, le=500),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> MaterializationsResponse:
    """List recent rows from the ``asset_materializations`` stream
    for this asset.

    The asset_graph key (``"document.chunks"``) is distinct from the
    lineage AssetKind enum (``"document"`` / ``"network_mapping"`` /
    ``...``). This endpoint maps via ``_KEY_TO_LINEAGE_KIND``. Keys
    without a mapping return an empty list (no materializations
    have been recorded for them via the lineage stream).

    Newest-first by ``emitted_at``; capped at ``limit`` (default 50,
    max 500).
    """
    ensure_asset_registrations()
    # Validate the asset exists; same 404 shape as the partitions
    # endpoint so the admin UI can render a consistent error.
    try:
        get_asset(asset_key)
    except AssetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"asset {_safe_asset_key_preview(asset_key)!r} not registered",
        ) from exc

    lineage_kind = _KEY_TO_LINEAGE_KIND.get(asset_key)
    if lineage_kind is None:
        return MaterializationsResponse(asset_key=asset_key, rows=[])

    with get_session() as session:
        # Tenant-scoped admins only see their tenant's materialization
        # stream; a system admin (no ambient tenant) sees every tenant's.
        tenant_id = get_tenant_id()
        stmt = (
            select(AssetMaterialization)
            .where(col(AssetMaterialization.asset_kind) == lineage_kind)
            .order_by(col(AssetMaterialization.emitted_at).desc())
            .limit(limit)
        )
        if tenant_id is not None:
            stmt = stmt.where(col(AssetMaterialization.tenant_id) == tenant_id)
        events = list(session.execute(stmt).scalars().all())

    return MaterializationsResponse(
        asset_key=asset_key,
        rows=[
            MaterializationRow(
                id=event.id,
                asset_kind=event.asset_kind,
                asset_id=event.asset_id,
                run_id=event.run_id,
                emitted_at=event.emitted_at.isoformat(),
                metadata_json=event.metadata_json,
            )
            for event in events
        ],
    )
