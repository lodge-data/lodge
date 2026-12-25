"""Stale materialization diagnostic and repair routes for admin assets."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, func, or_
from sqlmodel import select

from backend.api.admin_assets.execution_helpers import (
    _record_run_failures,
)
from backend.api.admin_assets.query_helpers import (
    _hydrate_asset_labels,
    _repair_asset_key,
    _row_tenant_id,
    _safe_asset_key_preview,
)
from backend.api.admin_assets.schemas import (
    AssetRunResultResponse,
    MaterializeRequest,
    MaterializeResponse,
    StaleMaterializationRow,
    StaleMaterializationsResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.modules.asset_graph.dispatch import UnknownPartitionKeyError
from backend.modules.assets import AssetKind, model_for

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get(
    "/assets/stale-materializations",
    response_model=StaleMaterializationsResponse,
    status_code=status.HTTP_200_OK,
)
def list_stale_materializations(
    limit: int = Query(default=50, ge=1, le=500),
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> StaleMaterializationsResponse:
    """List assets whose materialization is older than an upstream."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        mat = AssetMaterialization.__table__.c  # type: ignore[attr-defined]
        edge = AssetEdge.__table__.c  # type: ignore[attr-defined]
        latest = (
            select(  # type: ignore[call-overload]
                mat.asset_kind.label("asset_kind"),
                mat.asset_id.label("asset_id"),
                func.max(mat.emitted_at).label("latest_emitted_at"),
            )
            .group_by(mat.asset_kind, mat.asset_id)
            .subquery()
        )
        upstream_latest = latest.alias("upstream_latest")
        downstream_latest = latest.alias("downstream_latest")
        stmt = (
            select(  # type: ignore[call-overload]
                edge.upstream_kind,
                edge.upstream_id,
                edge.downstream_kind,
                edge.downstream_id,
                edge.edge_type,
                upstream_latest.c.latest_emitted_at.label("upstream_latest"),
                downstream_latest.c.latest_emitted_at.label("downstream_latest"),
            )
            .join(
                upstream_latest,
                and_(
                    upstream_latest.c.asset_kind == edge.upstream_kind,
                    upstream_latest.c.asset_id == edge.upstream_id,
                ),
            )
            .outerjoin(
                downstream_latest,
                and_(
                    downstream_latest.c.asset_kind == edge.downstream_kind,
                    downstream_latest.c.asset_id == edge.downstream_id,
                ),
            )
            .where(
                or_(
                    downstream_latest.c.latest_emitted_at.is_(None),
                    upstream_latest.c.latest_emitted_at > downstream_latest.c.latest_emitted_at,
                )
            )
            .order_by(upstream_latest.c.latest_emitted_at.desc())
            .limit(limit + 1)
        )
        if tenant_id is None:
            stmt = stmt.where(edge.tenant_id.is_(None))
        else:
            stmt = stmt.where(edge.tenant_id == tenant_id)

        raw_rows = list(session.execute(stmt).all())
        visible_rows = raw_rows[:limit]
        refs: set[tuple[AssetKind, uuid.UUID]] = set()
        parsed_rows: list[tuple[Any, AssetKind, AssetKind]] = []
        for row in visible_rows:
            try:
                upstream_kind = AssetKind(row.upstream_kind)
                downstream_kind = AssetKind(row.downstream_kind)
            except ValueError:
                continue
            refs.add((upstream_kind, row.upstream_id))
            refs.add((downstream_kind, row.downstream_id))
            parsed_rows.append((row, upstream_kind, downstream_kind))
        labels = _hydrate_asset_labels(session, refs)

    rows: list[StaleMaterializationRow] = []
    for row, upstream_kind, downstream_kind in parsed_rows:
        asset_name, project_id = labels.get((downstream_kind, row.downstream_id), (None, None))
        upstream_name, _ = labels.get((upstream_kind, row.upstream_id), (None, None))
        repair_key = _repair_asset_key(downstream_kind)
        rows.append(
            StaleMaterializationRow(
                asset_kind=downstream_kind,
                asset_id=row.downstream_id,
                asset_name=asset_name,
                project_id=project_id,
                latest_materialized_at=row.downstream_latest,
                upstream_kind=upstream_kind,
                upstream_id=row.upstream_id,
                upstream_name=upstream_name,
                upstream_latest_materialized_at=row.upstream_latest,
                edge_type=row.edge_type,
                repair_asset_key=repair_key,
                repair_partition_key=(
                    str(project_id)
                    if downstream_kind is AssetKind.NETWORK_GRAPH_PROJECTION
                    and project_id is not None
                    else str(row.downstream_id)
                    if repair_key is not None
                    else None
                ),
            )
        )
    return StaleMaterializationsResponse(
        rows=rows,
        total=len(rows),
        truncated=len(raw_rows) > limit,
    )


@router.post(
    "/assets/stale-materializations/repair",
    response_model=MaterializeResponse,
    status_code=status.HTTP_200_OK,
)
def repair_stale_materialization(
    body: MaterializeRequest,
    asset_kind: AssetKind = Query(...),
    asset_id: uuid.UUID = Query(...),
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> MaterializeResponse:
    repair_key = _repair_asset_key(asset_kind)
    if repair_key is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"no repair action is registered for asset kind {asset_kind.value!r}",
        )
    partition_key = body.partition_key or str(asset_id)
    with get_session() as session:
        row = session.get(model_for(asset_kind), asset_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="asset not found")
        row_tenant_id = _row_tenant_id(session, row)
        tenant_id = get_tenant_id()
        if tenant_id is not None and row_tenant_id is not None and row_tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="asset is outside the active tenant scope",
            )
        try:
            import backend.api.admin_assets.router as admin_assets_facade

            run = admin_assets_facade.dispatch_single_asset(
                session,
                repair_key,
                partition_key=partition_key,
            )
        except UnknownPartitionKeyError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"partition_key not registered for asset "
                    f"{_safe_asset_key_preview(repair_key)!r}: {exc}"
                ),
            ) from exc
        except (ValueError, RuntimeError) as exc:
            session.rollback()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        succeeded = sum(1 for result in run.per_asset if result.status.value == "success")
        failed = sum(1 for result in run.per_asset if result.status.value == "failed")
        skipped = sum(
            1 for result in run.per_asset if result.status.value == "skipped_upstream_failed"
        )
        _record_run_failures(
            session,
            run=run,
            source="stale_repair",
            partition_key=partition_key,
            tenant_id=tenant_id,
        )
        record_event(
            session=session,
            event_type="admin.asset.stale_repair",
            actor=admin,
            outcome="success" if failed == 0 else "partial_failure",
            target_type="asset",
            target_id=f"{asset_kind.value}:{asset_id}",
            details={
                "repair_asset_key": repair_key,
                "partition_key": partition_key,
                "succeeded": succeeded,
                "failed": failed,
                "skipped": skipped,
            },
        )
        session.commit()

    return MaterializeResponse(
        asset_key=repair_key,
        partition_key=partition_key,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        per_asset=[
            AssetRunResultResponse(
                key=result.key,
                status=result.status.value,
                error=result.error,
                duration_ms=result.duration_ms,
            )
            for result in run.per_asset
        ],
    )
