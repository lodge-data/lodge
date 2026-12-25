"""Identity-bound execution of the actual referenced SQL inputs."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from sqlalchemy import text
from sqlmodel import col, select

from backend.core.agent._data_unavailable import augment_data_error
from backend.core.agent._source_refs import source_ref
from backend.core.agent.project_sql_results import _source_refs_from_rows
from backend.core.agent.sql_exec.serialization import _json_safe_value
from backend.core.tables.branches.checkout_overrides import checkout_overrides_for_user
from backend.core.tables.duckdb import DuckDBQueryError
from backend.models.tables.data_tables import DataTable


@contextmanager
def agent_reader_scope(session_factory: Any, project_id: Any, user_id: Any, auth_user: Any):
    """Stamp the project's tenant and the agent's person for one SQL call.

    Every table and ontology read below runs as this person, and the agent
    operation is evaluated for them. A pipeline step that already reads as a
    different principal is refused.
    """
    from backend.core.agent.authorized_tools import agent_principal
    from backend.core.agent.pipeline_read_evidence import active
    from backend.core.auth.database_principal import database_principal
    from backend.core.middleware.principal_context import (
        get_access_principal,
        principal_scope,
    )
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.projects.projects import Project

    with session_factory() as session:
        caller = agent_principal(session, user_id, auth_user)
        project = session.get(Project, project_id)
        principal = database_principal(caller)
        current = get_access_principal() if active() else None
        if (
            project is None
            or not caller.user_id
            or (
                current is not None
                and (current.kind, current.principal_id) != (principal.kind, principal.principal_id)
            )
        ):
            raise PermissionError("SQL requires its current project reader")
        tenant = project.tenant_id
    with tenant_scope(tenant), principal_scope(principal):
        yield


class ProjectSqlExecution:
    @contextmanager
    def _reader_scope(self: Any):
        with agent_reader_scope(
            self._session_factory, self._project_id, self._user_id, self._auth_user
        ):
            yield

    def _execute_table_sql(
        self: Any,
        session: Any,
        sql: str,
        *,
        refs: set[str],
        max_rows: int,
        offset: int,
    ) -> dict[str, Any]:
        table_names = {table["pg_table_name"] for table in self._tables_meta}
        table_refs = sorted(ref for ref in refs if ref in table_names)
        if not table_refs:
            return {
                "error": "Query must reference at least one project DataTable or graph relation."
            }
        datatables = session.scalars(
            select(DataTable).where(
                DataTable.project_id == self._project_id,
                col(DataTable.pg_table_name).in_(table_refs),
                DataTable.status == "active",
                col(DataTable.archived_at).is_(None),
            )
        ).all()
        overrides = checkout_overrides_for_user(
            session,
            user_id=self._user_id,
            datatable_ids=[table.id for table in datatables],
        )
        try:
            from backend.core.agent.authorized_tools import agent_principal
            from backend.core.agent.project_sql_evidence import query_agent_tables
            from backend.core.tables.duckdb.types import QueryResult

            caller = agent_principal(session, self._user_id, self._auth_user)
            arrow = query_agent_tables(
                session,
                datatables,
                caller,
                f"SELECT * FROM ({sql}) AS _q LIMIT {max_rows + 1} OFFSET {offset}",
                source_sql=sql,
                transaction_overrides=overrides,
                max_rows=max_rows + 1,
            )
            result = QueryResult(columns=arrow.column_names, rows=arrow.to_pylist())
        except DuckDBQueryError as exc:
            return {"error": augment_data_error(f"Query failed: {str(exc)[:500]}", exc)}
        except Exception as exc:
            return {"error": augment_data_error(f"Query failed: {str(exc)[:500]}", exc)}
        rows = _json_safe_value(result.rows[:max_rows])
        return {
            "render_hint": "table",
            "columns": [{"name": column, "type": "UNKNOWN"} for column in result.columns],
            "rows": rows,
            "row_count": len(rows),
            "truncated": len(result.rows) > max_rows,
            "offset": offset,
            "source_refs": [
                source_ref(
                    kind="datatable",
                    asset_id=table.id,
                    locator=None,
                    label=table.display_name,
                    edge_type="cites",
                )
                for table in datatables
            ],
        }

    def _execute_postgres_sql(
        self: Any,
        session: Any,
        sql: str,
        *,
        max_rows: int,
        offset: int,
        has_graph_refs: bool,
        has_entity_refs: bool,
    ) -> dict[str, Any]:
        projection = None
        from backend.core.agent.project_sql_metrics import (
            layout_requested,
            stage_metrics,
            uses_metrics,
        )
        from backend.core.agent.sql_exec.validation import (
            _extract_cte_names,
            _extract_table_refs,
            _split_statements,
        )

        statement = _split_statements(sql)[0]
        refs = _extract_table_refs(statement) - _extract_cte_names(statement)
        if has_graph_refs and layout_requested(sql):
            return {
                "error": (
                    "Graph layout coordinates and LOD ranks are unavailable in SQL. "
                    "Use the current network workspace to inspect layout."
                )
            }
        metrics = has_graph_refs and uses_metrics(sql, refs)
        if has_graph_refs:
            projection_info = self._fresh_projection(session)
            if "error" in projection_info:
                return projection_info
            projection = projection_info["projection"]
        from backend.core.agent.project_sql_evidence import record_relations

        record_relations(
            session,
            self._project_id,
            sql,
            refs | ({"graph_projection"} if projection is not None else set()),
            projection,
        )
        metrics_available = True
        if projection is not None:
            if metrics:
                metrics_available = stage_metrics(session, projection)
            self._create_graph_temp_views(session, projection_id=projection.id, metrics=metrics)
        if has_entity_refs:
            # Ontology relations read live entities directly, so no projection
            # freshness gate -- operational facts stay queryable even when the
            # world projection is stale or absent.
            self._create_entity_temp_views(session)
        try:
            result = session.execute(
                text(f"SELECT * FROM ({sql}) AS _q LIMIT :limit OFFSET :offset"),
                {"limit": max_rows + 1, "offset": offset},
            )
            mappings = result.mappings().all()
        except Exception as exc:
            # A failed statement leaves the transaction aborted, and every
            # statement after it -- including the DROP VIEW below -- raises
            # InFailedSqlTransaction instead of running. Without this rollback
            # that second error escaped the ``finally`` and replaced the real
            # one, so the model saw "current transaction is aborted" on every
            # bad query and never learned what was wrong with it.
            session.rollback()
            return {"error": f"Graph/ontology SQL failed: {type(exc).__name__}: {str(exc)[:500]}"}
        finally:
            if has_entity_refs:
                # Two of these views share a name with the real table they read
                # (ontology_object_states, ontology_operation_runs), and pg_temp
                # precedes public in search_path -- so while they exist they
                # shadow those tables for anything else on this connection,
                # including ORM loads, which would then fail on columns the view
                # does not carry. The session's rollback drops them eventually;
                # bound it to this one query instead of trusting that.
                self._drop_entity_temp_views(session)
        rows = [_json_safe_value(dict(row)) for row in mappings[:max_rows]]
        source_refs: list[dict[str, Any]] = []
        if projection is not None:
            source_refs.append(
                source_ref(
                    kind="network_graph_projection",
                    asset_id=projection.id,
                    locator=None,
                    label="Network graph projection",
                    edge_type="cites",
                )
            )
        if has_entity_refs:
            # Cite the governed assets the ontology read surfaced so a
            # downstream artifact traces back to them. Pure graph reads keep
            # their single projection citation (unchanged).
            source_refs.extend(_source_refs_from_rows(rows))
        payload: dict[str, Any] = {
            "render_hint": "table",
            "columns": [
                {"name": key, "type": "UNKNOWN"} for key in (rows[0].keys() if rows else [])
            ],
            "rows": rows,
            "row_count": len(rows),
            "truncated": len(mappings) > max_rows,
            "offset": offset,
            "source_refs": source_refs,
        }
        if projection is not None:
            payload["graph_projection"] = self._graph_projection_payload(
                session, projection, metrics=metrics
            )
        if not metrics_available:
            from backend.core.agent.project_sql_metrics import METRICS_WITHHELD_NOTE

            payload["notes"] = [METRICS_WITHHELD_NOTE]
        return payload
