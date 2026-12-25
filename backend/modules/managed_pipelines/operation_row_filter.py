"""Shared row-filter semantics for governed operation handoffs."""

from __future__ import annotations

from typing import Any

from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def filter_operation_rows(
    config: dict[str, Any], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    raw_filter = config.get("row_filter")
    if raw_filter is None:
        return rows
    if not isinstance(raw_filter, dict):
        raise ManagedPipelineValidationError("row_filter must be an object")
    field = str(raw_filter.get("field") or "").strip()
    if not field:
        raise ManagedPipelineValidationError("row_filter.field must be a non-empty string")
    if "equals" in raw_filter:
        expected = _filter_scalar(raw_filter.get("equals"))
        return [row for row in rows if _filter_scalar(row.get(field)) == expected]
    if "not_equals" in raw_filter:
        expected = _filter_scalar(raw_filter.get("not_equals"))
        return [row for row in rows if _filter_scalar(row.get(field)) != expected]
    if "exists" in raw_filter:
        exists = bool(raw_filter.get("exists"))
        return [row for row in rows if (_filter_scalar(row.get(field)) != "") is exists]
    raise ManagedPipelineValidationError("row_filter must declare equals, not_equals, or exists")


def _filter_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


__all__ = ["filter_operation_rows"]
