"""Rule evaluator dispatch."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from sqlmodel import Session

from backend.models.operations.quality_runs import QualityRun
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets.types import AssetKind
from backend.modules.quality.column_stats import (
    compute_column_statistics,
    compute_referential_integrity_statistics,
)
from backend.modules.quality.evaluator_basic import (
    _eval_freshness,
    _eval_not_null,
    _eval_row_count_delta,
    _load_asset,
)
from backend.modules.quality.evaluator_columns import (
    _column_type,
    _compile_safe_regex,
    _eval_range,
    _eval_regex,
    _eval_unique,
    _parse_range_value,
    _range_family,
    _serialize_range_value,
)
from backend.modules.quality.evaluator_custom_sql import (
    _custom_sql_timeout,
    _eval_custom_sql,
    _metric_safe_row,
    _metric_safe_value,
    _project_tables_meta,
    _sql_sha256,
    _validate_custom_sql,
)
from backend.modules.quality.evaluator_referential import _eval_referential_integrity
from backend.modules.quality.evaluator_types import EvaluationResult, Handler
from backend.modules.quality.runs import record_quality_run

logger = logging.getLogger(__name__)

__all__ = [
    "HANDLERS",
    "EvaluationResult",
    "evaluate_rule",
    "_column_type",
    "_compile_safe_regex",
    "_custom_sql_timeout",
    "_eval_custom_sql",
    "_eval_freshness",
    "_eval_not_null",
    "_eval_range",
    "_eval_referential_integrity",
    "_eval_regex",
    "_eval_row_count_delta",
    "_eval_unique",
    "_load_asset",
    "_metric_safe_row",
    "_metric_safe_value",
    "_parse_range_value",
    "_project_tables_meta",
    "_range_family",
    "_serialize_range_value",
    "_sql_sha256",
    "_validate_custom_sql",
    "compute_column_statistics",
    "compute_referential_integrity_statistics",
]

HANDLERS: dict[str, Handler] = {
    "not_null": _eval_not_null,
    "freshness": _eval_freshness,
    "row_count_delta": _eval_row_count_delta,
    "unique": _eval_unique,
    "range": _eval_range,
    "regex": _eval_regex,
    "referential_integrity": _eval_referential_integrity,
    "custom_sql": _eval_custom_sql,
}


def evaluate_rule(
    session: Session,
    rule: DataQualityRule,
    *,
    ran_at: Optional[datetime] = None,
) -> QualityRun:
    """Dispatch, evaluate, and record a ``quality_runs`` row."""
    handler = HANDLERS.get(rule.rule_type)
    if handler is None:
        result = EvaluationResult(
            outcome="error",
            message=f"no handler for rule_type={rule.rule_type!r}",
        )
    else:
        try:
            kind = AssetKind(rule.asset_kind)
            asset = _load_asset(session, kind, rule.asset_id)
            if asset is None:
                result = EvaluationResult(
                    outcome="error",
                    message="asset missing or deleted",
                )
            else:
                result = handler(session, rule, asset)
        except Exception as exc:
            logger.exception("evaluate_rule raised for rule=%s", rule.id)
            result = EvaluationResult(
                outcome="error",
                message=f"evaluator raised: {exc!r}"[:1024],
            )
    return record_quality_run(
        session,
        rule=rule,
        outcome=result.outcome,
        metric=result.metric,
        message=result.message,
        ran_at=ran_at,
    )
