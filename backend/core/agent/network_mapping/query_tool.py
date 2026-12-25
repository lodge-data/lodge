"""Agent query tool for NetworkMapping drafts + publications.

Single ``query_network_mapping`` tool with an ``action`` param — same
shape as :class:`QueryQualitativeWorkspaceTool` so the LLM has one
predictable calling convention per workspace type.

Drafts and publications are both visible, tagged with
``kind: "live" | "publication"``.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Optional

from sqlmodel import col, select

from backend.core.agent.contracts import Tool
from backend.core.network.mappings.core import (
    FilterValidationError,
    MappingConfigError,
    build_facets,
    build_graph_from_tables,
)
from backend.core.publishing.service import list_visible_publications
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network_mappings import NetworkMapping


def _mapping_stats(payload: dict[str, Any]) -> tuple[int, int]:
    stats = payload.get("stats") or {}
    node_count = stats.get("node_count")
    edge_count = stats.get("edge_count")
    if not isinstance(node_count, int):
        node_count = len(payload.get("nodes") or [])
    if not isinstance(edge_count, int):
        edge_count = len(payload.get("edges") or [])
    return node_count, edge_count


def _filter_published_graph(
    payload: dict[str, Any],
    requested: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Apply ``requested`` filters to a frozen publication payload.

    Publications are read-only so we filter in Python against the
    snapshot, rather than round-tripping back to the DataTables (which
    may no longer exist). Unknown filter columns raise
    :class:`FilterValidationError` so callers get the same error shape
    as the draft path.
    """
    nodes: list[dict[str, Any]] = list(payload.get("nodes") or [])
    edges: list[dict[str, Any]] = list(payload.get("edges") or [])
    mapping_cfg = payload.get("mapping") or {}
    catalog = {
        spec["col"]: spec
        for spec in (mapping_cfg.get("filters") or [])
        if isinstance(spec, dict) and isinstance(spec.get("col"), str)
    }
    id_col = mapping_cfg.get("node_id_col")

    if not requested:
        return {
            "nodes": nodes,
            "edges": edges,
            "stats": {
                "node_count": len(nodes),
                "edge_count": len(edges),
                "truncated": False,
            },
        }

    for col_name in requested:
        if col_name not in catalog:
            raise FilterValidationError(f"Filter column {col_name!r} not in publication catalog")

    def _passes(record: dict[str, Any]) -> bool:
        for col_name, value in requested.items():
            spec = catalog[col_name]
            record_val = record.get(col_name)
            kind = spec.get("type")
            if kind == "multi":
                values = value if isinstance(value, list) else [value]
                if not values:
                    continue
                if record_val not in values:
                    return False
            elif kind in ("range", "daterange"):
                if not isinstance(value, dict):
                    raise FilterValidationError(f"Filter {col_name!r} expects {{min, max}} object")
                lo = value.get("min")
                hi = value.get("max")
                if lo is not None and (record_val is None or record_val < lo):
                    return False
                if hi is not None and (record_val is None or record_val > hi):
                    return False
            else:
                raise FilterValidationError(f"Unsupported filter type {kind!r} for {col_name!r}")
        return True

    filtered_nodes = [n for n in nodes if _passes(n)]
    surviving_ids = {n.get(id_col) for n in filtered_nodes} if id_col else None

    def _edge_passes(edge: dict[str, Any]) -> bool:
        if surviving_ids is not None:
            if edge.get("source") not in surviving_ids:
                return False
            if edge.get("target") not in surviving_ids:
                return False
        return True

    filtered_edges = [e for e in edges if _edge_passes(e)]

    return {
        "nodes": filtered_nodes,
        "edges": filtered_edges,
        "stats": {
            "node_count": len(filtered_nodes),
            "edge_count": len(filtered_edges),
            "truncated": False,
        },
    }


class QueryNetworkMappingTool(Tool):
    """Cross-domain (query-tier) tool for NetworkMapping drafts + publications."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id

    def name(self) -> str:
        return "query_network_mapping"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Inspect generic network mappings (drafts + published "
                "snapshots). Returns bindings, filter catalogs, facets, "
                "and filtered {nodes, edges, stats} graphs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_mappings",
                            "get_mapping_summary",
                            "list_filters",
                            "get_facets",
                            "query_graph",
                        ],
                    },
                    "mapping_id": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": ["live", "publication"],
                        "description": (
                            "'live' targets a draft NetworkMapping row; "
                            "'publication' targets a PublishedDataset row."
                        ),
                    },
                    "filters": {
                        "type": "object",
                        "description": (
                            "Filter catalog column -> value (for multi: "
                            "list of allowed values; for range/daterange: "
                            "{min?, max?} object)."
                        ),
                    },
                },
                "required": ["action"],
            },
        }

    def _load_draft(self, session, mapping_id: uuid.UUID) -> NetworkMapping:
        mapping = session.get(NetworkMapping, mapping_id)
        if mapping is None or mapping.project_id != self._project_id:
            raise ValueError(f"Network mapping {mapping_id} not found")
        return mapping

    def _load_publication(self, session, publication_id: uuid.UUID) -> PublishedDataset:
        row = session.get(PublishedDataset, publication_id)
        if row is None or row.project_id != self._project_id:
            raise ValueError(f"Publication {publication_id} not found")
        if row.source_type != "network":
            raise ValueError(f"Publication {publication_id} is not a network publication")
        if row.visibility == "personal" and row.published_by != self._user_id:
            raise ValueError(f"Publication {publication_id} not visible")
        return row

    def _list_drafts(self, session) -> list[dict[str, Any]]:
        rows = list(
            session.exec(
                select(NetworkMapping)
                .where(NetworkMapping.project_id == self._project_id)
                .order_by(col(NetworkMapping.created_at))
            ).all()
        )
        return [
            {
                "kind": "live",
                "id": str(r.id),
                "display_name": r.display_name,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    def _list_publications(self, session) -> list[dict[str, Any]]:
        rows = list_visible_publications(
            session,
            project_id=self._project_id,
            source_type="network",
            user_id=self._user_id,
        )
        entries: list[dict[str, Any]] = []
        for r in rows:
            node_count, edge_count = _mapping_stats(r.payload or {})
            entries.append(
                {
                    "kind": "publication",
                    "id": str(r.id),
                    "display_name": r.source_name_at_publish,
                    "label": r.label,
                    "visibility": r.visibility,
                    "published_by": str(r.published_by),
                    "published_at": r.created_at.isoformat() if r.created_at else None,
                    "node_count": node_count,
                    "edge_count": edge_count,
                }
            )
        return entries

    def _execute_sync(self, tool_input: dict) -> Any:
        action = tool_input.get("action")
        if not action:
            return {"error": "Missing required 'action' parameter."}

        mapping_id_raw = tool_input.get("mapping_id")
        kind = tool_input.get("kind")

        with self._session_factory() as session:
            if action == "list_mappings":
                publications = self._list_publications(session)
                return {"mappings": self._list_drafts(session) + publications}

            if not mapping_id_raw:
                return {"error": "mapping_id is required for this action"}
            try:
                mapping_id = uuid.UUID(mapping_id_raw)
            except ValueError:
                return {"error": f"Invalid mapping_id: {mapping_id_raw!r}"}

            if kind == "publication":
                pub = self._load_publication(session, mapping_id)
                return self._dispatch_publication(action, pub, tool_input)

            # Default to live/draft when kind is unset or "live".
            mapping = self._load_draft(session, mapping_id)
            return self._dispatch_draft(session, action, mapping, tool_input)

    def _dispatch_draft(
        self,
        session,
        action: str,
        mapping: NetworkMapping,
        tool_input: dict,
    ) -> Any:
        if action == "get_mapping_summary":
            return {
                "kind": "live",
                "id": str(mapping.id),
                "display_name": mapping.display_name,
                "bindings": {
                    "node_id_col": mapping.node_id_col,
                    "node_label_col": mapping.node_label_col,
                    "edge_source_col": mapping.edge_source_col,
                    "edge_target_col": mapping.edge_target_col,
                    "edge_weight_col": mapping.edge_weight_col,
                    "color_by_col": mapping.color_by_col,
                    "size_by_col": mapping.size_by_col,
                    "shape_by_col": mapping.shape_by_col,
                },
                "filters": list(mapping.filters or []),
            }

        if action == "list_filters":
            return {"filters": list(mapping.filters or [])}

        if action == "get_facets":
            try:
                return {"facets": build_facets(session, mapping)}
            except MappingConfigError as exc:
                return {"error": f"Invalid mapping config: {exc}"}

        if action == "query_graph":
            requested = tool_input.get("filters") or {}
            if not isinstance(requested, dict):
                return {"error": "filters must be a JSON object"}
            try:
                return build_graph_from_tables(session, mapping, requested_filters=requested)
            except FilterValidationError as exc:
                return {"error": str(exc)}
            except MappingConfigError as exc:
                return {"error": f"Invalid mapping config: {exc}"}

        return {"error": f"Unsupported action: {action}"}

    def _dispatch_publication(
        self,
        action: str,
        publication: PublishedDataset,
        tool_input: dict,
    ) -> Any:
        payload = publication.payload or {}
        mapping_cfg = payload.get("mapping") or {}

        if action == "get_mapping_summary":
            node_count, edge_count = _mapping_stats(payload)
            return {
                "kind": "publication",
                "id": str(publication.id),
                "display_name": publication.source_name_at_publish,
                "label": publication.label,
                "visibility": publication.visibility,
                "published_by": str(publication.published_by),
                "published_at": publication.created_at.isoformat()
                if publication.created_at
                else None,
                "bindings": {
                    k: mapping_cfg.get(k)
                    for k in (
                        "node_id_col",
                        "node_label_col",
                        "edge_source_col",
                        "edge_target_col",
                        "edge_weight_col",
                        "color_by_col",
                        "size_by_col",
                        "shape_by_col",
                    )
                },
                "filters": list(mapping_cfg.get("filters") or []),
                "stats": {
                    "node_count": node_count,
                    "edge_count": edge_count,
                },
            }

        if action == "list_filters":
            return {"filters": list(mapping_cfg.get("filters") or [])}

        if action == "get_facets":
            return {"facets": payload.get("facets") or {}}

        if action == "query_graph":
            requested = tool_input.get("filters") or {}
            if not isinstance(requested, dict):
                return {"error": "filters must be a JSON object"}
            try:
                return _filter_published_graph(payload, requested)
            except FilterValidationError as exc:
                return {"error": str(exc)}

        return {"error": f"Unsupported action: {action}"}

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as exc:
            return {"error": str(exc)}

    def is_read_only(self) -> bool:
        return True
