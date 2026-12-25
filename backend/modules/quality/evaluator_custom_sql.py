"""Custom-SQL quality evaluator handler."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from backend.core.agent.sql_exec.tool import ExecProjectSqlTool
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.sql.validation import _validate_select_only
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.quality.evaluator_types import EvaluationResult

_CUSTOM_SQL_DEFAULT_TIMEOUT_MS = 5000
_CUSTOM_SQL_MIN_TIMEOUT_MS = 100
_CUSTOM_SQL_MAX_TIMEOUT_MS = 30000
_CUSTOM_SQL_SAMPLE_LIMIT = 25
_CUSTOM_SQL_MAX_SQL_LENGTH = 20000
_CUSTOM_SQL_MAX_CELL_LENGTH = 4096


def _custom_sql_timeout(raw: Any) -> int:
    if raw is None:
        return _CUSTOM_SQL_DEFAULT_TIMEOUT_MS
    try:
        timeout_ms = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("custom_sql config.timeout_ms must be an integer") from exc
    if timeout_ms < _CUSTOM_SQL_MIN_TIMEOUT_MS or timeout_ms > _CUSTOM_SQL_MAX_TIMEOUT_MS:
        raise ValueError(
            "custom_sql config.timeout_ms must be between "
            f"{_CUSTOM_SQL_MIN_TIMEOUT_MS} and {_CUSTOM_SQL_MAX_TIMEOUT_MS}"
        )
    return timeout_ms


def _project_tables_meta(session: Session, asset: DataTable) -> list[dict[str, Any]]:
    stmt = select(DataTable).where(col(DataTable.project_id) == asset.project_id)
    tenant_id = getattr(asset, "tenant_id", None)
    if tenant_id is None:
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTable.tenant_id) == tenant_id)
    tables = session.scalars(stmt).all()
    from backend.core.tables.ingestion.column_schema import is_internal_column

    return [
        {
            "pg_table_name": table.pg_table_name,
            "display_name": table.display_name,
            "columns": [
                c
                for c in (table.columns or [])
                if isinstance(c, dict) and not is_internal_column(c.get("name", ""))
            ],
            "row_count": table.row_count,
        }
        for table in tables
    ]


def _validate_custom_sql(session: Session, asset: DataTable, raw_sql: Any) -> str:
    if not isinstance(raw_sql, str) or not raw_sql.strip():
        raise ValueError("custom_sql requires config.sql")
    if len(raw_sql) > _CUSTOM_SQL_MAX_SQL_LENGTH:
        raise ValueError(
            f"custom_sql config.sql must be <= {_CUSTOM_SQL_MAX_SQL_LENGTH} characters"
        )
    try:
        cleaned = _validate_select_only(raw_sql)
    except TransformExecutionError as exc:
        raise ValueError(f"custom_sql {exc}") from exc

    tables_meta = _project_tables_meta(session, asset)
    validator = ExecProjectSqlTool(lambda: session, asset.project_id, tables_meta)
    validation = validator._validate(cleaned)  # noqa: SLF001
    if isinstance(validation, dict):
        raise ValueError(f"custom_sql {validation['error']}")
    return cleaned


def _metric_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        safe = value
    elif isinstance(value, Decimal):
        safe = str(value)
    elif isinstance(value, (date, datetime)):
        safe = value.isoformat()
    elif isinstance(value, uuid.UUID):
        safe = str(value)
    elif isinstance(value, bytes):
        safe = value.hex()
    else:
        safe = str(value)
    if isinstance(safe, str) and len(safe) > _CUSTOM_SQL_MAX_CELL_LENGTH:
        return safe[:_CUSTOM_SQL_MAX_CELL_LENGTH]
    return safe


def _metric_safe_row(row: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(key): _metric_safe_value(value) for key, value in row.items()}


def _sql_sha256(sql: str) -> str:
    import hashlib

    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def _eval_custom_sql(session: Session, rule: DataQualityRule, asset: Any) -> EvaluationResult:
    """Controlled custom SQL rule."""
    if AssetKind(rule.asset_kind) is not AssetKind.DATATABLE:
        return EvaluationResult(outcome="error", message="custom_sql only applies to datatables")
    cfg = rule.config or {}
    try:
        timeout_ms = _custom_sql_timeout(cfg.get("timeout_ms"))
        sql = _validate_custom_sql(session, asset, cfg.get("sql"))
    except ValueError as exc:
        return EvaluationResult(outcome="error", message=str(exc))

    try:
        with session.begin_nested():
            session.execute(text(f"SET LOCAL statement_timeout = '{timeout_ms}ms'"))
            count_sql = text(
                f"SELECT COUNT(*) FROM ({sql}) AS custom_sql_violations"  # nosec B608 # nosemgrep
            )
            sample_sql = text(
                "SELECT * FROM "
                f"({sql}) AS custom_sql_violations "  # nosec B608 # nosemgrep
                "LIMIT :limit"
            )
            violation_count = int(session.execute(count_sql).scalar_one())
            sample_rows = [
                _metric_safe_row(row)
                for row in session.execute(
                    sample_sql,
                    {"limit": _CUSTOM_SQL_SAMPLE_LIMIT},
                )
                .mappings()
                .all()
            ]
    except SQLAlchemyError as exc:
        import logging

        logging.getLogger(__name__).exception(
            "custom_sql evaluator execution failed: rule=%s",
            rule.id,
        )
        return EvaluationResult(
            outcome="error",
            metric={
                "sql_sha256": _sql_sha256(sql),
                "timeout_ms": timeout_ms,
            },
            message=f"custom_sql execution failed: {exc.__class__.__name__}",
        )

    metric = {
        "sql_sha256": _sql_sha256(sql),
        "timeout_ms": timeout_ms,
        "sample_limit": _CUSTOM_SQL_SAMPLE_LIMIT,
        "violation_count": violation_count,
        "violation_sample": sample_rows,
    }
    if violation_count == 0:
        return EvaluationResult(outcome="pass", metric=metric)
    return EvaluationResult(
        outcome="fail",
        metric=metric,
        message=f"custom_sql returned {violation_count} violation rows",
    )
