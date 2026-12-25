"""Compatibility facade for SQL transform execution."""

# ruff: noqa: F401

from __future__ import annotations

from backend.core.transforms.errors import (
    TransformExecutionError,
    TransformResult,
)
from backend.core.transforms.sql.executor import (
    _execute_sql_transform_inner,
    execute_sql_transform,
)
from backend.core.transforms.sql.inputs import _sql_input_alias
from backend.core.transforms.sql.materialization import (
    _execute_via_postgres_legacy,
    _materialize_duckdb_arrow_result,
)
from backend.core.transforms.sql.validation import (
    _MSG_BAD_OUTPUT_NAME,
    _MSG_EXEC_FAILED,
    _MSG_NOT_SQL,
    _extract_schema_qualified_refs,
    _extract_table_refs_and_ctes,
    _user_attributable_sql_message,
    _validate_project_scoped,
    _validate_select_only,
)

__all__ = [
    "TransformExecutionError",
    "TransformResult",
    "execute_sql_transform",
]
