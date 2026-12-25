"""Execution branches for the sandboxed agent SQL tool."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import select as _select

from backend.core.agent._data_unavailable import augment_data_error
from backend.core.agent._source_refs import source_ref
from backend.core.agent.sql_exec.validation import _extract_table_refs
from backend.core.agent.sql_text import (
    rewrite_project_table_aliases,
    strip_trailing_statement_semicolons,
)
from backend.core.security.sql_safety import PG_IDENT_RE, build_data_table_name
from backend.core.tables.duckdb import DuckDBQueryError
from backend.core.tables.ingestion.column_schema import sanitize_column_name
from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)


class SqlExecExecutionMixin:
    _session_factory: Any
    _project_id: uuid.UUID
    _user_id: uuid.UUID | None

    def _refresh_tables_meta(self, session: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _validate(self, sql: str) -> Any:
        raise NotImplementedError

    def _resolve_datatables(self, session: Any, refs: set[str]) -> list[DataTable]:
        """Look up project-owned DataTable rows by pg_table_name."""
        if not refs:
            return []
        rows = session.scalars(
            _select(DataTable).where(
                DataTable.project_id == self._project_id,
                DataTable.pg_table_name.in_(refs),  # type: ignore[attr-defined]
            )
        ).all()
        return list(rows)

    def _query_arrow(self, session, sql, datatables, overrides, *, source_sql, derived_inputs=None):
        """Read the referenced tables admitted for the ``agent`` operation."""
        from backend.core.agent.authorized_tools import agent_principal
        from backend.core.agent.pipeline_read_evidence import begin_reader
        from backend.core.agent.project_sql_evidence import query_agent_tables

        begin_reader(session, self._project_id)
        caller = agent_principal(session, self._user_id)
        return query_agent_tables(
            session,
            datatables,
            caller,
            sql,
            source_sql=source_sql,
            transaction_overrides=overrides,
            derived_inputs=derived_inputs,
        )

    def _execute_select(self, sql: str, refs: set[str]) -> dict[str, Any]:
        """Run a validated SELECT via DuckDB-on-Parquet."""
        import backend.core.agent.sql_exec.tool as surface

        try:
            with self._session_factory() as session:
                datatables = self._resolve_datatables(session, refs)
                if not datatables:
                    return {
                        "error": "Query must reference at least one project data table.",
                    }
                from backend.core.tables.branches.checkout_overrides import (
                    checkout_overrides_for_user,
                )

                overrides = checkout_overrides_for_user(
                    session,
                    user_id=self._user_id,
                    datatable_ids=[datatable.id for datatable in datatables],
                )
                max_rows = surface.MAX_ROWS
                wrapped = f"SELECT * FROM ({sql}) AS _q LIMIT {max_rows + 1}"
                from backend.core.tables.duckdb.types import QueryResult

                arrow = self._query_arrow(session, wrapped, datatables, overrides, source_sql=sql)
                result = QueryResult(columns=arrow.column_names, rows=arrow.to_pylist())
                truncated = len(result.rows) > max_rows
                rows = surface._json_safe_value(result.rows[:max_rows])
                cursor_cols = [{"name": column, "type": "UNKNOWN"} for column in result.columns]
                return {
                    "render_hint": "table",
                    "rows": rows,
                    "columns": cursor_cols,
                    "row_count": len(rows),
                    "truncated": truncated,
                    "source_refs": [
                        source_ref(
                            kind="datatable",
                            asset_id=datatable.id,
                            locator=None,
                            label=datatable.display_name,
                            edge_type="cites",
                        )
                        for datatable in datatables
                    ],
                }
        except DuckDBQueryError as exc:
            return {"error": augment_data_error(f"Query failed: {str(exc)[:500]}", exc)}
        except Exception as exc:
            return {"error": augment_data_error(f"Query failed: {str(exc)[:500]}", exc)}

    def _execute_ctas(self, sql: str, save_as: str, refs: set[str]) -> dict[str, Any]:
        """Materialize the validated SELECT as a new DataTable."""
        import backend.core.agent.sql_exec.tool as surface

        display_name = (save_as or "").strip()
        if not display_name:
            return {"error": "save_as must be a non-empty display name"}

        sanitized = sanitize_column_name(display_name)
        pg_name = build_data_table_name(self._project_id, sanitized)
        if not PG_IDENT_RE.fullmatch(pg_name):
            return {"error": f"Generated table name is not safe: {pg_name!r}"}

        try:
            with self._session_factory() as session:
                datatables = self._resolve_datatables(session, refs)
                if not datatables:
                    return {
                        "error": "Query must reference at least one project data table.",
                    }
                from backend.core.tables.branches.checkout_overrides import (
                    checkout_overrides_for_user,
                )

                overrides = checkout_overrides_for_user(
                    session,
                    user_id=self._user_id,
                    datatable_ids=[datatable.id for datatable in datatables],
                )
                max_rows = surface.MAX_ROWS
                wrapped = f"SELECT * FROM ({sql}) AS _q LIMIT {max_rows + 1}"
                derived_inputs: list[dict[str, Any]] = []
                arrow_result = self._query_arrow(
                    session,
                    wrapped,
                    datatables,
                    overrides,
                    source_sql=sql,
                    derived_inputs=derived_inputs,
                )
                if arrow_result.num_rows > max_rows:
                    return {
                        "error": (
                            f"Result has more than {max_rows} rows; max "
                            f"allowed is {max_rows}. Add a LIMIT or "
                            "narrow the filter."
                        ),
                    }

                df = arrow_result.to_pandas()
                from backend.core.tables.ingestion.core import (
                    create_table_from_dataframe,
                    sanitize_and_deduplicate_columns,
                )

                df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
                from backend.core.agent.project_sql_evidence import inherit_derived_table

                dt = create_table_from_dataframe(
                    session=session,
                    project_id=self._project_id,
                    display_name=display_name,
                    df=df,
                    source_filename=f"exec_project_sql:{display_name}",
                    before_publish=lambda writer, output: inherit_derived_table(
                        writer, self._project_id, output, derived_inputs
                    ),
                )
                surface._emit_ctas_lineage(
                    session,
                    source_tables=datatables,
                    output_table=dt,
                    sql=sql,
                    save_as=display_name,
                    user_id=self._user_id,
                )

                return {
                    "render_hint": "table_created",
                    "table_id": str(dt.id),
                    "display_name": dt.display_name,
                    "pg_table_name": dt.pg_table_name,
                    "row_count": dt.row_count,
                    "columns": dt.columns,
                    "source_refs": [
                        *[
                            source_ref(
                                kind="datatable",
                                asset_id=datatable.id,
                                locator=None,
                                label=datatable.display_name,
                                edge_type="cites",
                            )
                            for datatable in datatables
                        ],
                        source_ref(
                            kind="datatable",
                            asset_id=dt.id,
                            locator=None,
                            label=dt.display_name,
                            edge_type="cites",
                        ),
                    ],
                }
        except DuckDBQueryError as exc:
            logger.exception("exec_project_sql CTAS failed")
            return {"error": augment_data_error(f"CTAS failed: {str(exc)[:500]}", exc)}
        except Exception as exc:
            logger.exception("exec_project_sql CTAS failed")
            return {"error": augment_data_error(f"CTAS failed: {str(exc)[:500]}", exc)}

    def _reader_scope(self):
        from backend.core.agent.project_sql_execution import agent_reader_scope

        return agent_reader_scope(self._session_factory, self._project_id, self._user_id, None)

    def _execute_sync(self, tool_input: dict) -> Any:
        with self._reader_scope():
            return self._execute_scoped(tool_input)

    def _execute_scoped(self, tool_input: dict) -> Any:
        sql = strip_trailing_statement_semicolons(tool_input.get("sql") or "")
        save_as = tool_input.get("save_as")
        with self._session_factory() as session:
            tables_meta = self._refresh_tables_meta(session)
        sql = rewrite_project_table_aliases(sql, tables_meta)
        validation = self._validate(sql)
        if isinstance(validation, dict):
            return validation

        statement, cte_names = validation
        refs = _extract_table_refs(statement) - cte_names

        if save_as:
            return self._execute_ctas(sql, save_as, refs)
        return self._execute_select(sql, refs)

    def execute_select_only(self, sql: str) -> Any:
        """Public entrypoint for callers that must never trigger CTAS."""
        with self._reader_scope():
            return self._execute_select_only_scoped(sql)

    def _execute_select_only_scoped(self, sql: str) -> Any:
        sql = strip_trailing_statement_semicolons(sql or "")
        with self._session_factory() as session:
            tables_meta = self._refresh_tables_meta(session)
        sql = rewrite_project_table_aliases(sql, tables_meta)
        validation = self._validate(sql)
        if isinstance(validation, dict):
            return validation
        statement, cte_names = validation
        refs = _extract_table_refs(statement) - cte_names
        return self._execute_select(sql, refs)

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        return await asyncio.to_thread(self._execute_sync, tool_input)
