"""Column statistics route for DataTables."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.ingestion.branching import visible_table_or_none

router = APIRouter()


class ColumnStatisticsResponse(BaseModel):
    column_name: str
    data_source: str
    row_count: int
    non_null_count: int
    null_count: int
    distinct_non_null_count: int
    duplicate_non_null_count: int
    min_value: Any | None
    max_value: Any | None
    sample_values: list[Any]
    duplicate_value_sample: list[Any]


@router.get(
    "/{table_id}/columns/{column_name}/stats",
    response_model=ColumnStatisticsResponse,
)
def get_column_statistics(
    table_id: uuid.UUID,
    column_name: str,
    sample_limit: int = Query(default=20, ge=1, le=100),
    user: AuthUser = Depends(get_current_user),
) -> ColumnStatisticsResponse:
    """Return per-column quality stats: counts, min/max, and samples."""
    from backend.modules.quality.column_stats import (
        ColumnStatsError,
        compute_column_statistics,
    )

    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            stats = compute_column_statistics(
                session,
                dt,
                column_name,
                sample_limit=sample_limit,
            )
        except ColumnStatsError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return ColumnStatisticsResponse(
            column_name=stats.column_name,
            data_source=stats.data_source,
            row_count=stats.row_count,
            non_null_count=stats.non_null_count,
            null_count=stats.null_count,
            distinct_non_null_count=stats.distinct_non_null_count,
            duplicate_non_null_count=stats.duplicate_non_null_count,
            min_value=stats.min_value,
            max_value=stats.max_value,
            sample_values=stats.sample_values,
            duplicate_value_sample=stats.duplicate_value_sample,
        )


__all__ = ["ColumnStatisticsResponse", "get_column_statistics", "router"]
