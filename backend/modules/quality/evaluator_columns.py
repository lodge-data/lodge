"""Column-scoped quality evaluator handlers."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets.types import AssetKind
from backend.modules.quality.column_stats import (
    ColumnStatsError,
)
from backend.modules.quality.evaluator_types import EvaluationResult

_NUMERIC_TYPES = {
    "bigint",
    "double",
    "double precision",
    "float",
    "float4",
    "float8",
    "int",
    "int2",
    "int4",
    "int8",
    "integer",
    "numeric",
    "number",
    "decimal",
    "real",
    "smallint",
}
_DATE_TYPES = {"date"}
_TIMESTAMP_TYPES = {
    "datetime",
    "timestamp",
    "timestamp with time zone",
    "timestamp without time zone",
    "timestamptz",
}
_REGEX_TEXT_TYPES = {
    "char",
    "character",
    "character varying",
    "string",
    "text",
    "uuid",
    "varchar",
}
_MAX_REGEX_PATTERN_LENGTH = 512
_MAX_REGEX_VALUE_LENGTH = 4096
_NESTED_QUANTIFIER_PATTERN = re.compile(r"\((?:[^()\\]|\\.)*[+*{](?:[^()\\]|\\.)*\)[+*{]")


def _column_type(datatable: Any, column_name: str) -> str | None:
    for entry in datatable.columns or []:
        if not isinstance(entry, dict) or entry.get("name") != column_name:
            continue
        raw_type = entry.get("type")
        if isinstance(raw_type, str):
            return " ".join(raw_type.lower().split())
        return None
    return None


def _range_family(column_type: str | None) -> str | None:
    if column_type in _NUMERIC_TYPES:
        return "numeric"
    if column_type in _DATE_TYPES:
        return "date"
    if column_type in _TIMESTAMP_TYPES:
        return "timestamp"
    return None


def _parse_range_value(value: Any, *, family: str, field: str) -> Any:
    if value is None:
        return None
    if family == "numeric":
        if isinstance(value, bool):
            raise ValueError(f"{field} must be numeric, not boolean")
        try:
            parsed_decimal = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"{field} must be numeric; got {value!r}") from exc
        if not parsed_decimal.is_finite():
            raise ValueError(f"{field} must be finite; got {value!r}")
        return parsed_decimal
    if family == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"{field} must be an ISO date; got {value!r}") from exc
        raise ValueError(f"{field} must be an ISO date; got {value!r}")
    if family == "timestamp":
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, str):
            raw = value.replace("Z", "+00:00")
            try:
                parsed = datetime.fromisoformat(raw)
            except ValueError as exc:
                raise ValueError(f"{field} must be an ISO timestamp; got {value!r}") from exc
        else:
            raise ValueError(f"{field} must be an ISO timestamp; got {value!r}")
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    raise ValueError(f"unsupported range family={family!r}")


def _serialize_range_value(value: Any, *, family: str) -> Any:
    if value is None:
        return None
    if family == "numeric":
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _eval_unique(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """Datatable column uniqueness check."""
    if AssetKind(rule.asset_kind) is not AssetKind.DATATABLE:
        return EvaluationResult(
            outcome="error",
            message="unique only applies to datatables",
        )
    cfg = rule.config or {}
    column = cfg.get("column")
    if not isinstance(column, str) or not column:
        return EvaluationResult(
            outcome="error",
            message="unique requires config.column",
        )
    try:
        import backend.modules.quality.evaluator as surface

        stats = surface.compute_column_statistics(session, asset, column)
    except ColumnStatsError as exc:
        return EvaluationResult(outcome="error", message=str(exc))
    metric = {
        "column": stats.column_name,
        "data_source": stats.data_source,
        "row_count": stats.row_count,
        "non_null_count": stats.non_null_count,
        "null_count": stats.null_count,
        "distinct_non_null_count": stats.distinct_non_null_count,
        "duplicate_non_null_count": stats.duplicate_non_null_count,
        "duplicate_value_sample": stats.duplicate_value_sample,
    }
    if stats.duplicate_non_null_count == 0:
        return EvaluationResult(outcome="pass", metric=metric)
    return EvaluationResult(
        outcome="fail",
        metric=metric,
        message=(
            f"column={stats.column_name!r} has "
            f"{stats.duplicate_non_null_count} duplicate non-null values"
        ),
    )


def _eval_range(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """Datatable column min/max check for numeric, date, and timestamp columns."""
    if AssetKind(rule.asset_kind) is not AssetKind.DATATABLE:
        return EvaluationResult(outcome="error", message="range only applies to datatables")
    cfg = rule.config or {}
    column = cfg.get("column")
    if not isinstance(column, str) or not column:
        return EvaluationResult(outcome="error", message="range requires config.column")
    raw_min = cfg.get("min")
    raw_max = cfg.get("max")
    if raw_min is None and raw_max is None:
        return EvaluationResult(
            outcome="error",
            message="range requires at least one of config.min or config.max",
        )
    column_type = _column_type(asset, column)
    family = _range_family(column_type)
    if family is None:
        return EvaluationResult(
            outcome="error",
            message=(
                f"range only supports numeric, date, and timestamp columns; "
                f"column={column!r} type={column_type!r}"
            ),
        )
    try:
        expected_min = _parse_range_value(raw_min, family=family, field="config.min")
        expected_max = _parse_range_value(raw_max, family=family, field="config.max")
    except ValueError as exc:
        return EvaluationResult(outcome="error", message=str(exc))
    if expected_min is not None and expected_max is not None and expected_min > expected_max:
        return EvaluationResult(outcome="error", message="range config.min must be <= config.max")
    try:
        import backend.modules.quality.evaluator as surface

        stats = surface.compute_column_statistics(session, asset, column)
        observed_min = _parse_range_value(
            stats.min_value,
            family=family,
            field=f"{column}.min_value",
        )
        observed_max = _parse_range_value(
            stats.max_value,
            family=family,
            field=f"{column}.max_value",
        )
    except (ColumnStatsError, ValueError) as exc:
        return EvaluationResult(outcome="error", message=str(exc))
    metric = {
        "column": stats.column_name,
        "column_type": column_type,
        "range_family": family,
        "data_source": stats.data_source,
        "row_count": stats.row_count,
        "non_null_count": stats.non_null_count,
        "null_count": stats.null_count,
        "observed_min": _serialize_range_value(observed_min, family=family),
        "observed_max": _serialize_range_value(observed_max, family=family),
        "allowed_min": _serialize_range_value(expected_min, family=family),
        "allowed_max": _serialize_range_value(expected_max, family=family),
    }
    if observed_min is None and observed_max is None:
        return EvaluationResult(outcome="pass", metric=metric)
    if expected_min is not None and observed_min is not None and observed_min < expected_min:
        return EvaluationResult(
            outcome="fail",
            metric=metric,
            message=f"column={stats.column_name!r} min is below config.min",
        )
    if expected_max is not None and observed_max is not None and observed_max > expected_max:
        return EvaluationResult(
            outcome="fail",
            metric=metric,
            message=f"column={stats.column_name!r} max is above config.max",
        )
    return EvaluationResult(outcome="pass", metric=metric)


def _compile_safe_regex(pattern: Any) -> re.Pattern[str]:
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("regex requires config.pattern")
    if len(pattern) > _MAX_REGEX_PATTERN_LENGTH:
        raise ValueError(f"regex pattern must be <= {_MAX_REGEX_PATTERN_LENGTH} characters")
    if _NESTED_QUANTIFIER_PATTERN.search(pattern):
        raise ValueError("regex pattern contains nested quantifiers")
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"regex pattern is invalid: {exc}") from exc


def _eval_regex(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """Datatable text-column regex check against sampled non-null values."""
    if AssetKind(rule.asset_kind) is not AssetKind.DATATABLE:
        return EvaluationResult(outcome="error", message="regex only applies to datatables")
    cfg = rule.config or {}
    column = cfg.get("column")
    if not isinstance(column, str) or not column:
        return EvaluationResult(outcome="error", message="regex requires config.column")
    column_type = _column_type(asset, column)
    if column_type not in _REGEX_TEXT_TYPES:
        return EvaluationResult(
            outcome="error",
            message=(
                f"regex only supports text-like columns; column={column!r} type={column_type!r}"
            ),
        )
    try:
        compiled = _compile_safe_regex(cfg.get("pattern"))
        import backend.modules.quality.evaluator as surface

        stats = surface.compute_column_statistics(session, asset, column)
    except (ColumnStatsError, ValueError) as exc:
        return EvaluationResult(outcome="error", message=str(exc))
    violation_sample: list[str] = []
    for value in stats.sample_values:
        text_value = str(value)
        if len(text_value) > _MAX_REGEX_VALUE_LENGTH:
            violation_sample.append(text_value[:_MAX_REGEX_VALUE_LENGTH])
            continue
        if compiled.fullmatch(text_value) is None:
            violation_sample.append(text_value)
    metric = {
        "column": stats.column_name,
        "column_type": column_type,
        "data_source": stats.data_source,
        "row_count": stats.row_count,
        "non_null_count": stats.non_null_count,
        "null_count": stats.null_count,
        "sample_count": len(stats.sample_values),
        "violation_sample": violation_sample,
    }
    if violation_sample:
        return EvaluationResult(
            outcome="fail",
            metric=metric,
            message=(
                f"column={stats.column_name!r} has "
                f"{len(violation_sample)} sampled values that do not match config.pattern"
            ),
        )
    return EvaluationResult(outcome="pass", metric=metric)
