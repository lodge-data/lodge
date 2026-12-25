"""Transform usage and execution-lineage routes."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_export_controls,
)
from backend.api.transforms.contracts import (
    TransformExecutionLineageResponse,
    TransformExecutionLineageRun,
    TransformUsageResponse,
)
from backend.api.transforms.helpers import (
    _materialization_for_run,
    _transform_input_refs,
    _transform_output_ref,
    _version_for_run,
    verify_transform_access,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.versions import AssetVersion
from backend.models.base import utcnow
from backend.models.transforms import Transform
from backend.models.transforms.usage_events import TransformUsageEvent
from backend.modules.assets import AssetKind
from backend.modules.transforms.metering import summarize_transform_usage

router = APIRouter(prefix="/transforms", tags=["transforms"])


@router.get(
    "/{transform_id}/usage",
    response_model=TransformUsageResponse,
)
def get_transform_usage(
    transform_id: uuid.UUID,
    since_days: int = Query(default=30, ge=1, le=365),
    user: AuthUser = Depends(get_current_user),
) -> TransformUsageResponse:
    """Per-transform usage aggregate over the last N days."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.metadata")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        since = utcnow() - timedelta(days=since_days)
        summary = summarize_transform_usage(session, transform_id, since)
        return TransformUsageResponse(
            total_runs=summary.total_runs,
            success_runs=summary.success_runs,
            error_runs=summary.error_runs,
            avg_duration_ms=summary.avg_duration_ms,
            total_duration_ms=summary.total_duration_ms,
            total_output_rows=summary.total_output_rows,
            last_run_at=summary.last_run_at,
            since=since,
            since_days=since_days,
        )


@router.get(
    "/{transform_id}/execution-lineage",
    response_model=TransformExecutionLineageResponse,
)
def get_transform_execution_lineage(
    transform_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=100),
    user: AuthUser = Depends(get_current_user),
) -> TransformExecutionLineageResponse:
    """Recent execution timeline with run, input, output, and version anchors."""
    with get_session() as session:
        transform = session.get(Transform, transform_id)
        if transform is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, transform, user, "asset.read.metadata")
        verify_project_export_controls(
            session,
            transform.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        events = list(
            session.scalars(
                select(TransformUsageEvent)
                .where(TransformUsageEvent.transform_id == transform_id)
                .order_by(col(TransformUsageEvent.emitted_at).desc())
                .limit(limit)
            )
        )
        versions = list(
            session.scalars(
                select(AssetVersion)
                .where(AssetVersion.asset_kind == AssetKind.TRANSFORM.value)
                .where(AssetVersion.asset_id == transform_id)
                .order_by(col(AssetVersion.created_at).desc())
            )
        )
        materializations: list[AssetMaterialization] = []
        if transform.output_asset_kind and transform.output_asset_id:
            materialization_rows = list(
                session.scalars(
                    select(AssetMaterialization)
                    .where(AssetMaterialization.asset_kind == transform.output_asset_kind)
                    .where(AssetMaterialization.asset_id == transform.output_asset_id)
                    .order_by(col(AssetMaterialization.emitted_at).desc())
                    .limit(limit * 2)
                )
            )
            transform_id_text = str(transform_id)
            materializations = [
                row
                for row in materialization_rows
                if (row.metadata_json or {}).get("transform_id") == transform_id_text
            ]

        return TransformExecutionLineageResponse(
            transform_id=transform.id,
            transform_version=transform.version,
            inputs=_transform_input_refs(session, transform),
            output=_transform_output_ref(session, transform),
            runs=[
                TransformExecutionLineageRun(
                    id=event.id,
                    kind=event.kind,
                    outcome=event.outcome,
                    duration_ms=event.duration_ms,
                    output_row_count=event.output_row_count,
                    output_bytes=event.output_bytes,
                    runner_exit_code=event.runner_exit_code,
                    emitted_at=event.emitted_at,
                    created_by=event.created_by,
                    version=_version_for_run(versions, event.emitted_at),
                    materialization=_materialization_for_run(
                        materializations,
                        event.emitted_at,
                    )
                    if event.outcome == "success"
                    else None,
                )
                for event in events
            ],
        )
