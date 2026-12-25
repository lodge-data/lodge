"""Agent-facing lineage tracing tool."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent._source_refs import source_ref
from backend.core.agent.contracts import Tool


class TraceLineageTool(Tool):
    """Agent-facing lineage trace and impact evidence."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        auth_user: Any | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "trace_lineage"

    def requires_source_refs(self) -> bool:
        return True

    def schema(self) -> dict:
        return {
            "name": "trace_lineage",
            "description": (
                "Trace recorded lineage evidence for an asset. Use upstream/explain "
                "to answer why a value or output exists, downstream/impact to see "
                "what depends on a source, and both for a local evidence map. The "
                "result cites recorded lineage edges, locators, emitters, stale "
                "segments, missing producers, and authorization boundaries."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "description": (
                            "Asset kind such as document, datatable, entity, "
                            "transform, or published_dataset."
                        ),
                    },
                    "asset_id": {
                        "type": "string",
                        "description": "Asset UUID to trace from.",
                    },
                    "direction": {
                        "type": "string",
                        "enum": ["upstream", "downstream", "both"],
                        "description": "upstream explains producers; downstream shows impact.",
                    },
                    "depth": {
                        "type": "integer",
                        "description": "Maximum hop depth, default 3, maximum 10.",
                    },
                    "max_nodes": {
                        "type": "integer",
                        "description": "Maximum nodes to return, default 100, maximum 500.",
                    },
                    "locator": {
                        "type": "object",
                        "description": (
                            "Optional sub-asset locator to filter the origin's first hop."
                        ),
                    },
                    "locator_role": {
                        "type": "string",
                        "enum": ["auto", "source", "target", "either"],
                        "description": "How to match locator against first-hop evidence.",
                    },
                },
                "required": ["kind", "asset_id"],
            },
        }

    def _execute_sync(self, tool_input: dict) -> Any:
        from backend.core.auth.base import AuthUser
        from backend.models.projects.projects import Project
        from backend.modules.asset_locators import (
            LocatorValidationError,
            validate_asset_locator,
        )
        from backend.modules.assets import AssetKind, model_for
        from backend.modules.lineage import (
            LineageDirection,
            TraceLocatorRole,
            trace_asset,
        )

        try:
            kind = AssetKind(tool_input["kind"])
            asset_id = uuid.UUID(str(tool_input["asset_id"]))
            direction = LineageDirection(tool_input.get("direction", "both"))
            depth = min(max(int(tool_input.get("depth", 3)), 0), 10)
            max_nodes = min(max(int(tool_input.get("max_nodes", 100)), 1), 500)
            locator_role = TraceLocatorRole(tool_input.get("locator_role", "auto"))
        except (KeyError, TypeError, ValueError) as exc:
            return {"error": f"Invalid trace_lineage input: {exc}"}

        locator = tool_input.get("locator")
        if locator is not None:
            if not isinstance(locator, dict):
                return {"error": "locator must be an object"}
            try:
                locator = validate_asset_locator(kind, locator, role=f"{kind.value} trace locator")
            except LocatorValidationError as exc:
                return {"error": str(exc)}

        with self._session_factory() as session:
            asset = session.get(model_for(kind), asset_id)
            if asset is None or asset.project_id != self._project_id:
                return {"error": "Asset not found"}
            project = session.get(Project, self._project_id)
            if project is None:
                return {"error": "Project not found"}
            auth_user = self._auth_user or AuthUser(
                user_id=str(self._user_id),
                email="agent@local",
                display_name="Agent",
                is_admin=False,
            )
            trace = trace_asset(
                session,
                asset_kind=kind,
                asset_id=asset_id,
                direction=direction,
                depth=depth,
                tenant_id=project.tenant_id,
                user=auth_user,
                origin_project_id=self._project_id,
                max_nodes=max_nodes,
                max_ms=1000,
                locator=locator,
                locator_role=locator_role,
            )

        emitted_refs: list[dict[str, Any]] = []
        seen_refs: set[tuple[str, str, str]] = set()
        for edge in trace.edges:
            for kind, asset_id, locator_value in (
                (edge.upstream_kind, edge.upstream_id, edge.locator),
                (edge.downstream_kind, edge.downstream_id, edge.target_locator),
            ):
                key = (kind.value, str(asset_id), repr(locator_value))
                if key in seen_refs:
                    continue
                seen_refs.add(key)
                emitted_refs.append(
                    source_ref(
                        kind=kind,
                        asset_id=asset_id,
                        locator=locator_value,
                        label=f"{kind.value}:{asset_id}",
                        edge_type="cites",
                    )
                )

        return {
            "summary": {
                "direction": trace.direction.value,
                "node_count": len(trace.nodes),
                "edge_count": len(trace.edges),
                "completeness": trace.statuses[0].code.value if trace.statuses else "unknown",
                "limits": {
                    "depth": trace.limits.depth,
                    "max_nodes": trace.limits.max_nodes,
                    "depth_limit_reached": trace.limits.depth_limit_reached,
                    "node_limit_reached": trace.limits.node_limit_reached,
                    "time_limit_reached": trace.limits.time_limit_reached,
                },
            },
            "statuses": [
                {
                    "code": status.code.value,
                    "severity": status.severity,
                    "message": status.message,
                    "node": (
                        f"{status.node_kind.value}:{status.node_id}"
                        if status.node_kind and status.node_id
                        else None
                    ),
                    "edge_id": str(status.edge_id) if status.edge_id else None,
                }
                for status in trace.statuses
            ],
            "nodes": [
                {
                    "kind": node.kind.value,
                    "id": str(node.id),
                    "depth": node.depth,
                    "state": node.state.value,
                    "staleness": node.staleness.value,
                    "latest_materialized_at": (
                        node.latest_materialized_at.isoformat()
                        if node.latest_materialized_at
                        else None
                    ),
                }
                for node in trace.nodes
            ],
            "evidence": [
                {
                    "edge_id": str(edge.id),
                    "relationship": (
                        f"{edge.upstream_kind.value}:{edge.upstream_id} "
                        f"-[{edge.edge_type}]-> "
                        f"{edge.downstream_kind.value}:{edge.downstream_id}"
                    ),
                    "source_locator": edge.locator,
                    "target_locator": edge.target_locator,
                    "emitter_kind": edge.emitter_kind,
                    "model_id": edge.model_id,
                    "conversation_id": str(edge.conversation_id) if edge.conversation_id else None,
                    "created_by": str(edge.created_by) if edge.created_by else None,
                    "created_at": edge.created_at.isoformat(),
                    "status_codes": [code.value for code in edge.status_codes],
                }
                for edge in trace.edges
            ],
            "source_refs": emitted_refs[:50],
        }

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def is_read_only(self) -> bool:
        return True
