"""Referential-integrity quality evaluator handler."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.quality.column_stats import ColumnStatsError
from backend.modules.quality.evaluator_types import EvaluationResult


def _eval_referential_integrity(
    session: Session, rule: DataQualityRule, asset: Any
) -> EvaluationResult:
    """Datatable column values must exist in a scoped target datatable column."""
    if AssetKind(rule.asset_kind) is not AssetKind.DATATABLE:
        return EvaluationResult(
            outcome="error",
            message="referential_integrity only applies to datatables",
        )
    cfg = rule.config or {}
    source_column = cfg.get("column")
    target_column = cfg.get("target_column")
    raw_target_table_id = cfg.get("target_table_id")
    if not isinstance(source_column, str) or not source_column:
        return EvaluationResult(
            outcome="error",
            message="referential_integrity requires config.column",
        )
    if not isinstance(target_column, str) or not target_column:
        return EvaluationResult(
            outcome="error",
            message="referential_integrity requires config.target_column",
        )
    try:
        target_table_id = uuid.UUID(str(raw_target_table_id))
    except (TypeError, ValueError):
        return EvaluationResult(
            outcome="error",
            message="referential_integrity requires config.target_table_id",
        )
    target = session.get(DataTable, target_table_id)
    if target is None:
        return EvaluationResult(outcome="error", message="target datatable missing or deleted")
    if target.project_id != asset.project_id:
        return EvaluationResult(
            outcome="error",
            message="target datatable must be in the same project",
        )
    if target.tenant_id != asset.tenant_id:
        return EvaluationResult(
            outcome="error",
            message="target datatable must be in the same tenant",
        )
    try:
        import backend.modules.quality.evaluator as surface

        stats = surface.compute_referential_integrity_statistics(
            session,
            asset,
            source_column,
            target,
            target_column,
        )
    except ColumnStatsError as exc:
        return EvaluationResult(outcome="error", message=str(exc))
    metric = {
        "source_column": stats.source_column,
        "target_table_id": str(target.id),
        "target_column": stats.target_column,
        "source_data_source": stats.source_data_source,
        "target_data_source": stats.target_data_source,
        "checked_row_count": stats.checked_row_count,
        "missing_row_count": stats.missing_row_count,
        "missing_distinct_count": stats.missing_distinct_count,
        "missing_value_sample": stats.missing_value_sample,
    }
    if stats.missing_row_count == 0:
        return EvaluationResult(outcome="pass", metric=metric)
    return EvaluationResult(
        outcome="fail",
        metric=metric,
        message=(
            f"column={stats.source_column!r} has "
            f"{stats.missing_row_count} values missing from target column"
        ),
    )
