"""Unified read-only project SQL tool for agent analysis."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from backend.api.network.projection_state import _projection_status
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.project_sql_catalog import ProjectSqlCatalog
from backend.core.agent.project_sql_execution import ProjectSqlExecution
from backend.core.agent.project_sql_relations import ENTITY_RELATIONS, GRAPH_RELATIONS
from backend.core.agent.project_sql_results import (
    _COARSE_ONTOLOGY_READ_NOTE,
    _row_cap,
    _scope,
)
from backend.core.agent.project_sql_views import ProjectSqlViews
from backend.core.agent.sql_exec.validation import (
    SqlExecValidationMixin,
    _extract_table_refs,
)
from backend.core.agent.sql_text import (
    rewrite_project_table_aliases,
    strip_trailing_statement_semicolons,
)
from backend.models.projects.projects import Project

DEFAULT_INLINE_ROWS = 200
MAX_INLINE_ROWS = 5_000
MAX_STAGE_QUERY_ROWS = 500_000
MAX_SQL_OFFSET = 2**53 - 1

GraphRelationName = Literal["graph_projection", "graph_nodes", "graph_edges"]


def _page_error(tool_input: dict[str, Any]) -> str | None:
    offset = tool_input.get("offset", 0)
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_SQL_OFFSET:
        return "offset must be a non-negative supported integer"
    if str(tool_input.get("action") or "").strip() == "sql":
        try:
            _row_cap(tool_input.get("max_rows"), DEFAULT_INLINE_ROWS, MAX_INLINE_ROWS)
        except ValueError as exc:
            return str(exc)
    return None


class QueryProjectSqlTool(
    ProjectSqlExecution, ProjectSqlViews, ProjectSqlCatalog, SqlExecValidationMixin, Tool
):
    """Run read-only SQL over project tables and curated graph relations."""

    _READ_TYPES = frozenset({"SELECT"})

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        tables_meta: list[dict[str, Any]],
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._tables_meta = tables_meta
        self._user_id = user_id
        self._auth_user = auth_user

    def _read_allowed(self, *, ontology: bool = True, assets: bool = True) -> bool:
        from backend.core.agent.authorized_tools import agent_principal
        from backend.core.authz.resolver import resolve_project_authz
        from backend.modules.permissions.unrestricted_reads import unrestricted_project_read

        with self._session_factory() as session:
            caller = agent_principal(session, self._user_id, self._auth_user)
            authz = resolve_project_authz(session, self._project_id, caller)
            return authz is not None and unrestricted_project_read(
                session,
                project_id=self._project_id,
                caller=caller,
                authz=authz,
                ontology=ontology,
                assets=assets,
            )

    def name(self) -> str:
        return "query_project_sql"

    def is_read_only(self) -> bool:
        return True

    def requires_source_refs(self) -> bool:
        return True

    def uncitable_reason(self, result: Any) -> str | None:
        """An ontology aggregate selects no id, so no asset stands behind it.

        This tool runs SQL the agent wrote, so unlike a search tool it cannot
        guarantee an id comes back. ``count(*) GROUP BY entity_type`` is a real
        result with nothing to cite, and the description above tells the agent
        to write exactly that. A DataTable read has no equivalent case: it
        cites the tables it read, which are themselves assets. There is no
        asset for an ontology relation to cite in the same way.
        """
        if not isinstance(result, dict) or not result.get("rows"):
            return None
        if result.get("source_refs"):
            return None
        return _COARSE_ONTOLOGY_READ_NOTE

    def paged_collections(self) -> dict[str, PageSpec]:
        paging = PageSpec(
            path="rows",
            offset_param="offset",
            limit_param="max_rows",
            carry_params=("action", "sql", "scope"),
        )
        source_paging = PageSpec(
            path="source_refs",
            offset_param="offset",
            limit_param="max_rows",
            carry_params=("action", "sql", "scope"),
        )
        return {"rows": paging, "source_refs": source_paging}

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Read-only SQL runtime for project analysis. Use action='catalog' "
                "to inspect available project DataTables and graph relations. "
                "Use action='sql' for a single SELECT or WITH...SELECT statement. "
                "DataTable SQL uses the Iceberg-aware DuckDB table path. Graph SQL "
                "uses the current fresh network projection relations graph_projection, "
                "graph_nodes, and graph_edges. graph_nodes.properties is the resolved "
                "entity's JSONB property bag, so aggregate business facts over the "
                "governed graph here rather than the raw source DataTables: traverse "
                "graph_edges by relationship_type and read numeric properties off the "
                "connected nodes, for example SELECT n.entity_id, n.label, "
                "sum((c.properties->>'annual_premium_usd')::numeric) FROM graph_nodes n "
                "JOIN graph_edges g ON g.to_entity_id = n.entity_id AND "
                "g.relationship_type = 'issued_through' JOIN graph_nodes c ON "
                "c.entity_id = g.from_entity_id WHERE n.entity_type = 'credit_union' "
                "GROUP BY 1, 2. graph_nodes/graph_edges cover only WORLD entity types "
                "and need a fresh projection; operational facts (computed governed "
                "facts an action can change, stratum='operational') are excluded from "
                "the projection, so read them from ontology_entities / "
                "ontology_relationships instead. Those two relations read live entities "
                "and relationships directly (all strata, no layout metrics, no "
                "projection required): SELECT entity_id, label, "
                "properties->>'loss_ratio' FROM ontology_entities WHERE entity_type = "
                "'credit_union_exposure_fact'. An operational object's STATE is not a "
                "property: it lives in ontology_object_states, which is what "
                "allowed_source_states is checked against when an operation is "
                "proposed. Read it there before planning work over a set of records, "
                "for example SELECT state, count(*) FROM ontology_object_states WHERE "
                "entity_type = 'candidate_enrichment' GROUP BY 1, and join it to "
                "ontology_entities on entity_id to see which records are still "
                "actionable. It holds one row per entity per branch, so filter "
                "project_branch_id when joining. ontology_operation_runs lists "
                "proposed and executed runs: a run left in a non-terminal status "
                "(draft, pending_approval, approved, executing, pending_output_review) "
                "blocks its target's "
                "next operation, and control_ontology_operation can only cancel one "
                "by operation_run_id, so enumerate them here first, for example "
                "SELECT operation_run_id, operation_type_name, target_label, status "
                "FROM ontology_operation_runs WHERE status NOT IN ('succeeded', "
                "'failed', 'cancelled'). Mixed table+graph SQL is rejected; "
                "stage bounded results separately and join/analyze with run_python. "
                "For network workspace visual requests, compute graph structure here "
                "before controlling the pane: prominent neighborhoods should query "
                "graph_nodes where degree > 0 and order by pagerank, degree, or "
                "betweenness, for example SELECT entity_id, label, degree, pagerank "
                "FROM graph_nodes WHERE degree > 0 ORDER BY pagerank DESC, degree "
                "DESC LIMIT 20; paths should query graph_edges/graph_nodes to verify "
                "that the entities are connected before highlighting them."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["catalog", "sql"]},
                    "scope": {
                        "type": "string",
                        "enum": ["all", "tables", "graph"],
                        "description": (
                            "Filters which relations action='catalog' lists; "
                            "ignored by action='sql'. Defaults to all."
                        ),
                    },
                    "sql": {
                        "type": "string",
                        "description": "Single read-only SELECT or WITH...SELECT statement.",
                    },
                    "max_rows": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_INLINE_ROWS,
                        "description": (
                            f"Inline result cap. Default {DEFAULT_INLINE_ROWS}, "
                            f"max {MAX_INLINE_ROWS}."
                        ),
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": MAX_SQL_OFFSET,
                        "description": "Rows to skip when continuing a prior result.",
                    },
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict[str, Any]) -> Any:
        from fastapi import HTTPException

        from backend.core.agent.supervised_reads.process_admission import ReaderBusy
        from backend.core.agent.supervised_reads.process_runner import (
            ReaderLimitError,
            ReaderProcessError,
        )
        from backend.core.agent.supervised_reads.process_runtime import execute_isolated_reader

        error = _page_error(tool_input)
        if error:
            return {"error": error}
        try:
            result, tables_meta = await execute_isolated_reader(
                session_factory=self._session_factory,
                project_id=self._project_id,
                user_id=self._user_id,
                fallback_workspace_id=None,
                auth_user=self._auth_user,
                arguments=tool_input,
                reader_kind="project_sql",
                tables_meta=self._tables_meta,
            )
            if tables_meta is not None:
                self._tables_meta = tables_meta
            return result
        except HTTPException as exc:
            if exc.status_code != 202:
                raise
            return {
                "error": "Network analysis is being prepared. Retry this query when ready.",
                "preparation": exc.detail,
            }
        except ReaderBusy:
            return {"error": "SQL readers are busy or unavailable. Try again shortly."}
        except ReaderLimitError:
            return {"error": "SQL query exceeds the request or response size limit."}
        except ReaderProcessError:
            return {"error": "SQL reader stopped before completing the query."}

    def execute_select_only(self, sql: str, *, max_rows: int | None = None) -> Any:
        with self._reader_scope():
            return self._execute_select_scoped(sql, max_rows=max_rows)

    def _execute_select_scoped(self, sql: str, *, max_rows: int | None = None) -> Any:
        with self._session_factory() as session:
            from backend.core.agent.pipeline_read_evidence import begin_reader

            begin_reader(session, self._project_id)
            self._refresh_tables_meta(session)
        return self._execute_sql(sql, max_rows=max_rows or MAX_STAGE_QUERY_ROWS)

    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        error = _page_error(tool_input)
        if error:
            return {"error": error}
        with self._reader_scope():
            return self._execute_scoped(tool_input)

    def _execute_scoped(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        action = str(tool_input.get("action") or "").strip()
        offset = tool_input.get("offset", 0)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"error": "offset must be a non-negative integer"}
        if action == "catalog":
            scope = _scope(tool_input.get("scope"))
            if not self._read_allowed(ontology=scope != "tables", assets=scope != "graph"):
                return {"error": "Permission denied: use governed queries for restricted data."}
            with self._session_factory() as session:
                from backend.core.agent.pipeline_read_evidence import begin_reader

                begin_reader(session, self._project_id)
                if scope != "tables":
                    from backend.core.agent.authorized_tools import agent_principal
                    from backend.core.authz.resolver import resolve_project_authz

                    caller = agent_principal(session, self._user_id, self._auth_user)
                    authz = resolve_project_authz(session, self._project_id, caller)
                    if authz is None or "operation.run.read" not in authz.capabilities:
                        return {"error": "Permission denied for operation-run catalog data."}
                self._refresh_tables_meta(session)
                from backend.core.agent.project_sql_evidence import record_catalog

                record_catalog(session, self, scope)
                # The graph/ontology catalog (projection status + entity counts)
                # is discarded for scope='tables', so skip its queries entirely.
                graph_catalog = (
                    self._graph_catalog(session)
                    if scope in {"all", "graph"}
                    else {"relations": [], "graph_projection": None}
                )
            result = self._catalog(scope=scope, graph_catalog=graph_catalog)
            if offset:
                result["rows"] = result["rows"][offset:]
                result["row_count"] = len(result["rows"])
                result["source_refs"] = self._source_refs_for_catalog(result["rows"])
            result["offset"] = offset
            return result
        if action == "sql":
            return self._execute_sql(
                str(tool_input.get("sql") or ""),
                max_rows=_row_cap(tool_input.get("max_rows"), DEFAULT_INLINE_ROWS, MAX_INLINE_ROWS),
                offset=offset,
            )
        return {"error": f"unknown action: {action!r}"}

    def _execute_sql(self, raw_sql: str, *, max_rows: int, offset: int = 0) -> dict[str, Any]:
        sql = strip_trailing_statement_semicolons(raw_sql)
        if not sql:
            return {"error": "No SQL query provided"}
        with self._session_factory() as session:
            from backend.core.agent.pipeline_read_evidence import begin_reader

            begin_reader(session, self._project_id)
            self._refresh_tables_meta(session)
            sql = rewrite_project_table_aliases(sql, self._tables_meta)
            validation = self._validate(sql)
            if isinstance(validation, dict):
                return validation
            statement, cte_names = validation
            refs = _extract_table_refs(statement) - cte_names
            ontology = bool(refs & (set(GRAPH_RELATIONS) | set(ENTITY_RELATIONS)))
            assets = bool(refs - set(GRAPH_RELATIONS) - set(ENTITY_RELATIONS))
            if not self._read_allowed(ontology=ontology, assets=assets):
                return {"error": "Permission denied: use governed queries for restricted data."}
            if "ontology_operation_runs" in refs:
                from backend.core.agent.authorized_tools import agent_principal
                from backend.core.authz.resolver import resolve_project_authz

                caller = agent_principal(session, self._user_id, self._auth_user)
                authz = resolve_project_authz(session, self._project_id, caller)
                if authz is None or "operation.run.read" not in authz.capabilities:
                    return {"error": "Permission denied for operation runs."}
            graph_refs = refs & set(GRAPH_RELATIONS)
            entity_refs = refs & set(ENTITY_RELATIONS)
            # graph and ontology relations both resolve to postgres temp views, so
            # they compose freely; only DataTables run on the separate DuckDB path.
            postgres_refs = graph_refs | entity_refs
            table_names = {table["pg_table_name"] for table in self._tables_meta}
            table_refs = refs & table_names
            if postgres_refs and table_refs:
                return {
                    "error": (
                        "Mixed graph/ontology and DataTable SQL is not supported. Query "
                        "graph/ontology and table results separately, then join bounded "
                        "exports in run_python."
                    )
                }
            if postgres_refs:
                return self._execute_postgres_sql(
                    session,
                    sql,
                    max_rows=max_rows,
                    offset=offset,
                    has_graph_refs=bool(graph_refs),
                    has_entity_refs=bool(entity_refs),
                )
            return self._execute_table_sql(
                session, sql, refs=refs, max_rows=max_rows, offset=offset
            )

    def _fresh_projection(self, session: Any, *, allow_missing: bool = False) -> dict[str, Any]:
        project = session.get(Project, self._project_id)
        if project is None:
            return {"error": "Project not found"}
        projection, status, current_signature = _projection_status(
            session,
            project_id=self._project_id,
            tenant_id=project.tenant_id,
        )
        if projection is None or status != "fresh":
            payload = {
                "status": status,
                "current_signature": current_signature,
                "message": "Network graph SQL requires a fresh graph projection.",
            }
            if allow_missing:
                return payload
            return {"error": payload["message"], "graph_projection": payload}
        return {"projection": projection}

    def _validate(self, sql: str) -> Any:
        base = super()._validate(sql)
        if isinstance(base, dict):
            return base
        return base

    @property
    def _allowed_relation_names(self) -> set[str]:
        return (
            {table["pg_table_name"] for table in self._tables_meta}
            | set(GRAPH_RELATIONS)
            | set(ENTITY_RELATIONS)
        )


__all__ = [
    "DEFAULT_INLINE_ROWS",
    "ENTITY_RELATIONS",
    "GRAPH_RELATIONS",
    "MAX_INLINE_ROWS",
    "MAX_STAGE_QUERY_ROWS",
    "QueryProjectSqlTool",
]
