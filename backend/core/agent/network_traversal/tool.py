"""Agent-facing bounded traversal tool over the resolved ontology projection."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import ExitStack
from typing import Any

from backend.api.network.projection_state import _projection_status
from backend.core.agent.contracts import Tool
from backend.core.agent.network_traversal.contracts import (
    DEFAULT_MAX_HOPS,
    DEFAULT_MAX_NODES,
    DEFAULT_MAX_RESULTS,
    MAX_FILTER_VALUES,
    MAX_HOPS,
    MAX_NODES,
    MAX_RESULTS,
    MAX_START_IDS,
    MAX_TARGET_IDS,
    parse_request,
)
from backend.core.agent.network_traversal.engine import traverse_projection
from backend.core.agent.network_traversal.refs import resolve_request_ids
from backend.core.agent.network_traversal.rendering import render_result
from backend.core.agent.network_traversal.sources import (
    projection_source_ref,
    projection_summary,
)
from backend.core.agent.ontology_project_argument import PROJECT_ID_PROPERTY, target_project
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.projects.projects import Project


class TraverseOntologyTool(Tool):
    """Return bounded shortest paths and a workspace-ready subgraph."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "traverse_ontology"

    def is_read_only(self) -> bool:
        return True

    def requires_source_refs(self) -> bool:
        return True

    def search_hint(self) -> str:
        return "Traverse multi-hop ontology relationships and return shortest paths"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Traverse the resolved ontology graph from one or more known entity IDs. "
                "Returns one bounded shortest path per matched entity, labels "
                "and relationship evidence, explicit missing/unreachable IDs, truncation "
                "reasons, and a subgraph ready for control_network_workspace. Use this "
                "instead of manually joining graph_edges for multi-hop impact chains. "
                "Reads the project you work in or another project the person you act "
                "for can read (project_id). An entity id merged into another traverses "
                "from its survivor, and a deleted id is reported with its tombstone in "
                "entity_refs."
            ),
            "parameters": {
                "type": "object",
                "required": ["start_entity_ids"],
                "properties": {
                    "project_id": PROJECT_ID_PROPERTY,
                    "start_entity_ids": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_START_IDS,
                        "items": {"type": "string", "format": "uuid"},
                        "description": "Resolved entity IDs where traversal begins.",
                    },
                    "target_entity_ids": {
                        "type": "array",
                        "maxItems": MAX_TARGET_IDS,
                        "items": {"type": "string", "format": "uuid"},
                        "description": (
                            "Optional exact destinations. Traversal stops after all "
                            "projection-resident targets are reached or max_hops is exhausted."
                        ),
                    },
                    "target_entity_types": {
                        "type": "array",
                        "maxItems": MAX_FILTER_VALUES,
                        "items": {"type": "string"},
                        "description": (
                            "Optional destination entity types. Intermediate nodes may "
                            "have any type."
                        ),
                    },
                    "relationship_types": {
                        "type": "array",
                        "maxItems": MAX_FILTER_VALUES,
                        "items": {"type": "string"},
                        "description": (
                            "Optional allowed relationship types. Empty means all types."
                        ),
                    },
                    "direction": {
                        "type": "string",
                        "enum": ["outbound", "inbound", "both"],
                        "description": "Direction relative to each frontier node.",
                    },
                    "max_hops": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_HOPS,
                        "description": f"Maximum path length; default {DEFAULT_MAX_HOPS}.",
                    },
                    "max_nodes": {
                        "type": "integer",
                        "minimum": 2,
                        "maximum": MAX_NODES,
                        "description": (
                            f"Maximum visited nodes; default {DEFAULT_MAX_NODES}. "
                            "Limit exhaustion is reported explicitly."
                        ),
                    },
                    "max_results": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_RESULTS,
                        "description": (
                            f"Maximum returned destination paths; default {DEFAULT_MAX_RESULTS}."
                        ),
                    },
                },
            },
        }

    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        parsed = parse_request(tool_input)
        if isinstance(parsed, dict):
            return parsed
        request, target_types, max_results = parsed

        with self._session_factory() as session, ExitStack() as stack:
            project_id = target_project(
                session,
                home_project_id=self._project_id,
                requested=tool_input.get("project_id"),
                auth_user=self._auth_user,
            )
            if isinstance(project_id, dict):
                return project_id
            stack.enter_context(owner_main_scope(project_id, session))
            authz = resolve_project_authz(
                session,
                project_id,
                self._auth_user or self._user_id or "",
            )
            if authz is None:
                return {"error": "Project not found or not accessible"}
            project = session.get(Project, project_id)
            if project is None:
                return {"error": "Project not found or not accessible"}
            request, entity_refs = resolve_request_ids(
                session, project_id=project_id, tenant_id=project.tenant_id, request=request
            )
            projection, status, current_signature = _projection_status(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
            )
            if projection is None or status != "fresh":
                return {
                    "error": "Ontology traversal requires a fresh network graph projection",
                    "graph_projection": {
                        "status": status,
                        "current_signature": current_signature,
                    },
                }
            if not request.start_entity_ids:
                return {
                    "error": "None of the start_entity_ids exist: every one was deleted",
                    "entity_refs": entity_refs,
                    "graph_projection": projection_summary(projection),
                    "source_refs": [projection_source_ref(projection)],
                }

            traversal = traverse_projection(
                session,
                project_id=project_id,
                projection=projection,
                request=request,
            )
            if not traversal.parents:
                return {
                    "error": "None of the start_entity_ids exist in the fresh projection",
                    "missing_start_entity_ids": [
                        str(value) for value in traversal.missing_start_ids
                    ],
                    "entity_refs": entity_refs,
                    "graph_projection": projection_summary(projection),
                    "source_refs": [projection_source_ref(projection)],
                }
            rendered = render_result(
                session,
                project_id=project_id,
                tenant_id=project.tenant_id,
                projection=projection,
                request=request,
                traversal=traversal,
                target_types=target_types,
                max_results=max_results,
            )
            if entity_refs:
                rendered["entity_refs"] = entity_refs
            return rendered

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(self._execute_sync, tool_input)


__all__ = ["TraverseOntologyTool"]
