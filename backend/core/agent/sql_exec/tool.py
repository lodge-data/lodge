"""Sandboxed SQL execution against a project's DataTables.

Safety layers:

1. Validation accepts one SELECT or WITH...SELECT statement only.
2. Referenced tables must be CTEs or active DataTables in the current project.
3. Schema-qualified names, SELECT...INTO, and privileged server functions are rejected.
4. SELECT and CTAS paths run through the shared DuckDB-on-Parquet table reader.
5. Result size is capped by MAX_ROWS; CTAS refuses oversized materializations.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import select as _select

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.sql_exec.execution import SqlExecExecutionMixin
from backend.core.agent.sql_exec.lineage import _emit_ctas_lineage
from backend.core.agent.sql_exec.serialization import _json_safe_value
from backend.core.agent.sql_exec.validation import (
    _DENIED_FUNCTIONS,
    SqlExecValidationMixin,
    _extract_cte_names,
    _extract_table_refs,
    _find_denied_function,
    _has_select_into,
    _split_statements,
    _statement_type,
)
from backend.models.tables.data_tables import DataTable

__all__ = [
    "ExecProjectSqlTool",
    "MAX_ROWS",
    "STATEMENT_TIMEOUT",
    "_CTAS_LINEAGE_EDGE_TYPE",
    "_DENIED_FUNCTIONS",
    "_emit_ctas_lineage",
    "_extract_cte_names",
    "_extract_table_refs",
    "_find_denied_function",
    "_has_select_into",
    "_json_safe_value",
    "_split_statements",
    "_statement_type",
]

MAX_ROWS = 500_000
STATEMENT_TIMEOUT = "30s"
_CTAS_LINEAGE_EDGE_TYPE = "derived_from"


class ExecProjectSqlTool(
    SqlExecValidationMixin,
    SqlExecExecutionMixin,
    Tool,
):
    """Run a single sandboxed SQL statement against project DataTables."""

    _READ_TYPES = frozenset({"SELECT"})

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        tables_meta: list[dict],
        *,
        user_id: uuid.UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._tables_meta = tables_meta
        self._user_id = user_id

    def name(self) -> str:
        return "exec_project_sql"

    def requires_source_refs(self) -> bool:
        return True

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Two tools in one signature. Without save_as this is a bounded
        # SELECT that returns rows and changes nothing. With it, the
        # SELECT is wrapped in CREATE TABLE AS and a new DataTable is
        # registered against the project.
        return "table_write" if _ctas_target(tool_input) else permissions.READ

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        target = _ctas_target(tool_input)
        if not target:
            return None
        # The statement is the whole point of the approval: a table name
        # tells the operator nothing about what is about to be computed
        # or which project tables it reads.
        statement = " ".join(str(tool_input.get("sql") or "").split())
        return ToolPreview(
            summary=f"Create DataTable {target!r} from a SQL query",
            subject=f"datatable:{target}",
            details=[("new table", target), ("statement", statement or "(empty)")],
        )

    def schema(self) -> dict:
        table_desc = "\n".join(
            (
                f"  - {table['display_name']} (id={table.get('id', '?')}, "
                f"pg={table['pg_table_name']}, {table['row_count']} rows): "
                + ", ".join(f"{column['name']} ({column['type']})" for column in table["columns"])
            )
            for table in self._tables_meta
        )
        return {
            "name": "exec_project_sql",
            "description": (
                "Execute a single sandboxed SQL statement against this "
                "project's data tables. Use this for data wrangling "
                "(joins, unpivots, deduplication, derived columns) when "
                "a result must be materialized as a DataTable.\n\n"
                "Two modes:\n"
                "  * SELECT mode (save_as omitted): returns rows inline, "
                f"capped at {MAX_ROWS} rows. The statement must be a "
                "single SELECT or WITH...SELECT.\n"
                "  * CTAS mode (save_as set): the SELECT is wrapped into "
                "CREATE TABLE AS and a new DataTable is registered. The "
                "display name is sanitized; the Postgres table name is "
                "chosen by the server.\n\n"
                "Safety: only this project's tables are reachable; every "
                "query must reference at least one. Schema-qualified "
                "names (public.*, information_schema.*, pg_catalog.*) "
                "are rejected. DDL/DML (INSERT, UPDATE, DELETE, DROP, "
                "ALTER, TRUNCATE, CREATE, SELECT...INTO) is rejected "
                "even with save_as set — the tool owns the CREATE TABLE "
                "wrapping. Multiple statements are rejected. "
                "Server-state functions (pg_read_file, pg_ls_dir, "
                "lo_import, dblink, ...) are rejected. "
                f"Statement timeout: {STATEMENT_TIMEOUT}.\n\n"
                f"Available tables:\n{table_desc}"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": (
                            "A single DuckDB-compatible SELECT (or WITH...SELECT) "
                            "statement. Reference project tables by their "
                            "pg_table_name, exact display_name, or the catalog "
                            "DataTable id; display names and ids are rewritten "
                            "to pg_table_name. Prefer pg_table_name and do NOT "
                            "qualify with a schema."
                        ),
                    },
                    "save_as": {
                        "type": "string",
                        "description": (
                            "Optional. When present, the SELECT result is "
                            "materialized as a new project DataTable with "
                            "this display name. Omit to return rows inline."
                        ),
                    },
                },
                "required": ["sql"],
            },
        }

    @staticmethod
    def _table_meta(row: DataTable) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "pg_table_name": row.pg_table_name,
            "display_name": row.display_name,
            "columns": row.columns or [],
            "row_count": row.row_count or 0,
        }

    def _refresh_tables_meta(self, session: Any) -> list[dict[str, Any]]:
        from backend.core.agent.authorized_tools import agent_principal
        from backend.core.agent.project_sql_catalog import agent_usable_tables

        rows = session.scalars(
            _select(DataTable).where(
                DataTable.project_id == self._project_id,
                DataTable.status == "active",
            )
        ).all()
        caller = agent_principal(session, self._user_id)
        self._tables_meta = [
            self._table_meta(row)
            for row in agent_usable_tables(session, self._project_id, caller, rows)
        ]
        return self._tables_meta


def _ctas_target(tool_input: dict[str, Any]) -> str:
    """The DataTable name a CTAS call would create, or "" for a plain SELECT."""
    return str(tool_input.get("save_as") or "").strip()
