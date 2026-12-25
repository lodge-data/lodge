"""ProjectSqlCatalog helpers for identity-bound project SQL."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Callable

from sqlalchemy import text
from sqlmodel import col, select

from backend.core.agent._source_refs import source_ref
from backend.core.agent.project_sql_relations import (
    ENTITY_RELATIONS,
    GRAPH_RELATIONS,
)
from backend.core.agent.project_sql_results import _projection_payload
from backend.core.agent.project_sql_views import COMMUNITY_COUNT_SQL
from backend.models.tables.data_tables import DataTable


class ProjectSqlCatalog:
    _project_id: uuid.UUID
    _tables_meta: list[dict[str, Any]]
    _user_id: uuid.UUID | None
    _auth_user: Any
    _fresh_projection: Callable[..., dict[str, Any]]
    _create_graph_temp_views: Callable[..., None]
    _create_entity_temp_views: Callable[..., None]
    _drop_entity_temp_views: Callable[..., None]

    def _catalog(self, *, scope: str, graph_catalog: dict[str, Any]) -> dict[str, Any]:
        relations: list[dict[str, Any]] = []
        if scope in {"all", "tables"}:
            relations.extend(
                {
                    "name": table["pg_table_name"],
                    "kind": "datatable",
                    "display_name": table["display_name"],
                    "row_count": table["row_count"],
                    "columns": table["columns"],
                    "backend": "iceberg_duckdb",
                    "id": table["id"],
                }
                for table in self._tables_meta
            )
        if scope in {"all", "graph"}:
            relations.extend(graph_catalog["relations"])
        source_refs = self._source_refs_for_catalog(relations)
        graph_projection = graph_catalog.get("graph_projection")
        if scope in {"all", "graph"} and isinstance(graph_projection, dict):
            projection_id = graph_projection.get("projection_id")
            if projection_id:
                source_refs.append(
                    source_ref(
                        kind="network_graph_projection",
                        asset_id=str(projection_id),
                        locator=None,
                        label="Network graph projection",
                        edge_type="cites",
                    )
                )
        result = {
            "render_hint": "table",
            "columns": ["name", "kind", "backend", "row_count", "columns"],
            "rows": relations,
            "row_count": len(relations),
            "graph_projection": graph_catalog.get("graph_projection"),
            "source_refs": source_refs,
        }
        if isinstance(graph_projection, dict) and graph_projection.get("notes"):
            result["notes"] = list(graph_projection["notes"])
        return result

    def _graph_catalog(self, session: Any) -> dict[str, Any]:
        projection_info = self._fresh_projection(session, allow_missing=True)
        projection = projection_info.get("projection")
        payload = None
        if projection is not None:
            from backend.core.agent.project_sql_evidence import record_relations
            from backend.core.agent.project_sql_metrics import (
                METRICS_WITHHELD_NOTE,
                stage_metrics,
            )

            record_relations(
                session,
                self._project_id,
                "SELECT count(*) FROM graph_projection",
                {"graph_projection"},
                projection,
            )
            metrics_available = stage_metrics(session, projection)
            self._create_graph_temp_views(session, projection_id=projection.id, metrics=True)
            payload = self._graph_projection_payload(session, projection, metrics=True)
            if not metrics_available:
                payload["notes"] = [METRICS_WITHHELD_NOTE]
        node_count = payload["node_count"] if payload is not None else 0
        edge_count = payload["edge_count"] if payload is not None else 0
        row_counts = {
            "graph_projection": 1 if projection is not None else 0,
            "graph_nodes": node_count,
            "graph_edges": edge_count,
        }
        entity_counts = self._entity_relation_counts(session)
        relations = [
            {
                "name": name,
                "kind": "graph",
                "display_name": name.replace("_", " ").title(),
                "row_count": row_counts[name],
                "columns": spec["columns"],
                "backend": "postgres_projection",
            }
            for name, spec in GRAPH_RELATIONS.items()
        ]
        relations.extend(
            {
                "name": name,
                "kind": "ontology",
                "display_name": name.replace("_", " ").title(),
                "row_count": entity_counts[name],
                "columns": spec["columns"],
                "backend": "postgres_entities",
            }
            for name, spec in ENTITY_RELATIONS.items()
        )
        return {
            "graph_projection": (payload if payload is not None else projection_info),
            "relations": relations,
        }

    def _graph_projection_payload(
        self, session: Any, projection: Any, *, metrics=False
    ) -> dict[str, Any]:
        payload = _projection_payload(projection)
        payload.pop("community_count")
        community_count = f", ({COMMUNITY_COUNT_SQL}) AS community_count" if metrics else ""
        payload.update(
            session.execute(
                text(
                    "SELECT (SELECT count(*) FROM pg_temp.graph_nodes) AS node_count, "
                    "(SELECT count(*) FROM pg_temp.graph_edges) AS edge_count" + community_count
                )
            )
            .mappings()
            .one()
        )
        return payload

    def _entity_relation_counts(self, session: Any) -> dict[str, int]:
        """Count the same governed branch views that SQL actually exposes."""
        self._create_entity_temp_views(session)
        try:
            return {
                name: session.execute(text(f"SELECT count(*) FROM pg_temp.{name}")).scalar_one()
                for name in ENTITY_RELATIONS
            }
        finally:
            self._drop_entity_temp_views(session)

    def _source_refs_for_catalog(self, relations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        refs: list[dict[str, Any]] = []
        for relation in relations:
            if relation.get("kind") != "datatable":
                continue
            asset_id = relation.get("id")
            if not asset_id:
                continue
            refs.append(
                source_ref(
                    kind="datatable",
                    asset_id=str(asset_id),
                    locator=None,
                    label=str(relation.get("display_name") or relation.get("name")),
                    edge_type="cites",
                )
            )
        return refs

    @staticmethod
    def _table_meta(row: DataTable) -> dict[str, Any]:
        return {
            "id": str(row.id),
            "pg_table_name": row.pg_table_name,
            "display_name": row.display_name,
            "source_filename": row.source_filename,
            "columns": row.columns or [],
            "row_count": row.row_count or 0,
        }

    def _refresh_tables_meta(self, session: Any) -> list[dict[str, Any]]:
        from backend.core.agent.authorized_tools import agent_principal
        from backend.core.authz.resolver import resolve_project_authz

        caller = agent_principal(session, self._user_id, self._auth_user)
        authz = resolve_project_authz(session, self._project_id, caller)
        if authz is None or not {"asset.read.metadata", "asset.read.content"} <= authz.capabilities:
            self._tables_meta = []
            return []

        rows = session.scalars(
            select(DataTable)
            .where(DataTable.project_id == self._project_id)
            .where(DataTable.status == "active")
            .where(col(DataTable.archived_at).is_(None))
            .order_by(col(DataTable.display_name).asc())
        ).all()
        usable = agent_usable_tables(session, self._project_id, caller, rows)
        self._tables_meta = [self._table_meta(row) for row in usable]
        return self._tables_meta


def agent_usable_tables(
    session: Any, project_id: uuid.UUID, caller: Any, rows: Sequence[DataTable]
) -> list[DataTable]:
    """The listed tables an agent SQL statement may name, in their original order.

    A table the person cannot read, or whose ``agent`` requirement they do not
    meet on the table or any column, is neither listed nor accepted as a
    relation. The statement that reads a table records its own inputs.
    """
    from backend.core.agent.asset_access import admitted_agent_assets
    from backend.modules.assets import AssetKind

    return admitted_agent_assets(
        session,
        project_id=project_id,
        asset_kind=AssetKind.DATATABLE,
        rows=rows,
        user=caller,
        record_reads=False,
    )
