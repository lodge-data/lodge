"""Asset-level quality evaluator handlers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session

from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets.registry import model_for
from backend.modules.assets.types import AssetKind
from backend.modules.quality.evaluator_types import EvaluationResult


def _load_asset(session: Session, kind: AssetKind, asset_id: uuid.UUID) -> Optional[Any]:
    """Fetch the asset row; None if it disappeared before evaluation."""
    try:
        model = model_for(kind)
    except KeyError:
        return None
    return session.get(model, asset_id)


def _eval_not_null(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """Asset-level "has any data" check."""
    size_attr = {
        AssetKind.DOCUMENT: "chunk_count",
        AssetKind.DATATABLE: "row_count",
        AssetKind.ENTITY: "mention_count",
    }.get(AssetKind(rule.asset_kind))
    if size_attr is None:
        return EvaluationResult(
            outcome="error",
            message=(
                f"not_null has no size signal for kind={rule.asset_kind!r}; "
                "use a column-scoped rule type instead."
            ),
        )
    value = getattr(asset, size_attr, None)
    if value is None:
        return EvaluationResult(
            outcome="error",
            message=f"{size_attr} is None on this asset",
        )
    if int(value) > 0:
        return EvaluationResult(
            outcome="pass",
            metric={"size": int(value)},
            message=f"{size_attr}={value}",
        )
    return EvaluationResult(
        outcome="fail",
        metric={"size": 0},
        message=f"{size_attr}=0",
    )


def _eval_freshness(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """``updated_at`` within ``max_age_hours``."""
    cfg = rule.config or {}
    raw = cfg.get("max_age_hours")
    try:
        max_age_hours = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        max_age_hours = None
    if max_age_hours is None or max_age_hours <= 0:
        return EvaluationResult(
            outcome="error",
            message=(f"freshness requires config.max_age_hours > 0; got {raw!r}."),
        )
    updated_at: Optional[datetime] = getattr(asset, "updated_at", None)
    if updated_at is None:
        return EvaluationResult(
            outcome="error",
            message="asset has no updated_at column",
        )
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - updated_at
    age_hours = age.total_seconds() / 3600.0
    metric = {
        "age_hours": round(age_hours, 2),
        "max_age_hours": max_age_hours,
    }
    if age_hours <= max_age_hours:
        return EvaluationResult(outcome="pass", metric=metric)
    return EvaluationResult(
        outcome="fail",
        metric=metric,
        message=f"age={age_hours:.1f}h > max={max_age_hours}h",
    )


def _eval_row_count_delta(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """Datatable row_count inside ``[config.min, config.max]``."""
    if AssetKind(rule.asset_kind) is not AssetKind.DATATABLE:
        return EvaluationResult(
            outcome="error",
            message="row_count_delta only applies to datatables",
        )
    cfg = rule.config or {}
    raw_min = cfg.get("min")
    raw_max = cfg.get("max")
    try:
        min_val = int(raw_min) if raw_min is not None else None
        max_val = int(raw_max) if raw_max is not None else None
    except (TypeError, ValueError):
        return EvaluationResult(
            outcome="error",
            message=(
                f"row_count_delta bounds must be integers; got min={raw_min!r} max={raw_max!r}."
            ),
        )
    if min_val is None and max_val is None:
        return EvaluationResult(
            outcome="error",
            message="row_count_delta requires at least one of config.min or config.max",
        )
    row_count = int(getattr(asset, "row_count", 0))
    metric = {"row_count": row_count, "min": min_val, "max": max_val}
    if min_val is not None and row_count < min_val:
        return EvaluationResult(
            outcome="fail",
            metric=metric,
            message=f"row_count={row_count} < min={min_val}",
        )
    if max_val is not None and row_count > max_val:
        return EvaluationResult(
            outcome="fail",
            metric=metric,
            message=f"row_count={row_count} > max={max_val}",
        )
    return EvaluationResult(outcome="pass", metric=metric)
