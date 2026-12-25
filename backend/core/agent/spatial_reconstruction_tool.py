"""Governed agent tool for versioned spatial reconstruction revisions."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import record_agent_action
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.core.spatial.reconstruction import (
    MAX_RECONSTRUCTION_ENTITIES,
    create_reconstruction_revision,
    parse_reconstruction_entities,
)
from backend.core.spatial.site_model_scope import visible_site_model_query
from backend.core.spatial.visual_node_bindings import visual_node_binding_entity_ids
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind


class RefineSpatialReconstructionTool(Tool):
    """Create an immutable reconstruction revision from existing ontology entities."""

    def __init__(self, session_factory, project_id: uuid.UUID, *, user_id=None, auth_user=None):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "refine_spatial_reconstruction"

    def is_read_only(self) -> bool:
        return False

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_write"

    def search_hint(self) -> str:
        return "reconstruct spatial scan place geometry entities digital twin"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview:
        entities = tool_input.get("entities")
        entities = entities if isinstance(entities, list) else []
        names = [
            str(item.get("name") or item.get("entity_id"))
            for item in entities[:8]
            if isinstance(item, dict)
        ]
        return ToolPreview(
            summary=f"Create spatial reconstruction revision with {len(entities)} entities",
            subject=f"site-model:{tool_input.get('site_model_id', 'unknown')}",
            details=[
                ("revision", str(tool_input.get("revision_name") or "Agent reconstruction")),
                ("entities", ", ".join(names) + ("…" if len(entities) > 8 else "")),
            ],
            reversible=True,
        )

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Create a reviewed, immutable reconstruction revision over a scanned spatial "
                "model. Every proposed object must already be an ontology entity (use "
                "materialize_ontology_records first). The entities array is the complete "
                "reconstructed scene for this revision. Positions and dimensions are local "
                "metres in Lodge's Z-up frame. Use geometry_file_id for an existing governed GLB "
                "when the observed shape is not genuinely box-like; dimensions_m is only for an "
                "evidence-backed box. Preserve uncertainty and concrete scan evidence; never "
                "present inferred hidden geometry or physics as observed fact."
            ),
            "parameters": {
                "type": "object",
                "required": ["site_model_id", "revision_name", "entities"],
                "properties": {
                    "site_model_id": {"type": "string", "format": "uuid"},
                    "revision_name": {"type": "string", "maxLength": 256},
                    "observed_at": {
                        "type": "string",
                        "format": "date-time",
                        "description": (
                            "Timezone-aware world time represented by this geometry revision. "
                            "Defaults to the revision creation time."
                        ),
                    },
                    "entities": {
                        "type": "array",
                        "maxItems": MAX_RECONSTRUCTION_ENTITIES,
                        "items": {
                            "type": "object",
                            "required": [
                                "entity_id",
                                "name",
                                "position_m",
                                "confidence",
                                "evidence",
                            ],
                            "oneOf": [
                                {"required": ["dimensions_m"]},
                                {"required": ["geometry_file_id"]},
                            ],
                            "properties": {
                                "entity_id": {"type": "string", "format": "uuid"},
                                "name": {"type": "string"},
                                "position_m": {
                                    "type": "array",
                                    "items": {"type": "number"},
                                    "minItems": 3,
                                    "maxItems": 3,
                                },
                                "dimensions_m": {
                                    "type": "array",
                                    "items": {"type": "number"},
                                    "minItems": 3,
                                    "maxItems": 3,
                                },
                                "geometry_file_id": {
                                    "type": "string",
                                    "format": "uuid",
                                    "description": (
                                        "Project File asset containing validated entity-local "
                                        "GLB geometry. Provide this or dimensions_m, never both."
                                    ),
                                },
                                "visual_node_bindings": {
                                    "type": "array",
                                    "maxItems": 512,
                                    "description": (
                                        "Exact validated GLB node paths mapped one-to-one to "
                                        "existing ontology part entities. This establishes visual "
                                        "identity and lineage, not inferred metric physics."
                                    ),
                                    "items": {
                                        "type": "object",
                                        "required": ["entity_id", "node_path"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "entity_id": {"type": "string", "format": "uuid"},
                                            "node_path": {
                                                "type": "array",
                                                "items": {"type": "string", "minLength": 1},
                                                "minItems": 1,
                                                "maxItems": 32,
                                            },
                                        },
                                    },
                                },
                                "render_mode": {
                                    "type": "string",
                                    "enum": [
                                        "overlay_and_reconstruction",
                                        "reconstruction_only",
                                    ],
                                    "description": (
                                        "Use reconstruction_only when this entity geometry "
                                        "semantically decomposes surfaces already present in "
                                        "the source model, preventing duplicate overlay geometry."
                                    ),
                                },
                                "orientation_degrees": {
                                    "type": "array",
                                    "items": {"type": "number"},
                                    "minItems": 3,
                                    "maxItems": 3,
                                },
                                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                                "evidence": {"type": "string", "minLength": 1, "maxLength": 4000},
                            },
                        },
                    },
                },
            },
        }

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._run, tool_input)
        except Exception as exc:  # noqa: BLE001 - tool errors are operator-facing
            return {"ok": False, "error": str(exc)}

    def _run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        specs = tool_input.get("entities")
        parsed = parse_reconstruction_entities(specs)
        if not isinstance(specs, list):
            raise ValueError("entities must be an array")
        model_id = uuid.UUID(str(tool_input.get("site_model_id")))
        revision_name = str(tool_input.get("revision_name") or "").strip()
        if not revision_name:
            raise ValueError("revision_name is required")

        with self._session_factory() as session:
            require_project_capabilities(
                session,
                self._project_id,
                self._auth_user,
                "ontology.data.write",
                action="refine spatial reconstruction",
            )
            requested_entity_ids = {item["entity_id"] for item in parsed} | set().union(
                *(visual_node_binding_entity_ids(item["visual_node_bindings"]) for item in parsed)
            )
            if agent_hidden_ids(session, self._project_id, AssetKind.ENTITY, requested_entity_ids):
                raise ValueError("one or more reconstruction entities are missing or inaccessible")
            if any(item["geometry_file_id"] is not None for item in parsed):
                verify_project_export_controls(
                    session,
                    self._project_id,
                    self._auth_user,
                    operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
                )
            source = session.exec(visible_site_model_query(model_id)).first()
            if source is None or source.project_id != self._project_id or source.status != "ready":
                raise ValueError("site model is not a ready model in this project")
            source_site_model_id = source.id
            source_facility_entity_id = source.facility_entity_id
            revision = create_reconstruction_revision(
                session,
                project_id=self._project_id,
                source=source,
                revision_name=revision_name,
                specs=specs,
                actor_id=self._user_id,
                trigger_kind="agent_spatial_reconstruction",
                projector_id="agent_spatial_reconstruction",
                observed_at=tool_input.get("observed_at"),
            )
            tenant_id = get_project_tenant_id(session, self._project_id)
            action_recorded = record_agent_action(
                session,
                context=self._invocation_context,
                target_kind=AssetKind.ENTITY,
                target_id=source_facility_entity_id,
                action=self.name(),
                tenant_id=tenant_id,
                user_id=self._user_id,
                extra={
                    "site_model_id": str(revision.id),
                    "source_site_model_id": str(source_site_model_id),
                },
            )
            session.commit()
            return {
                "ok": True,
                "site_model_id": str(revision.id),
                "version": revision.version,
                "observed_at": revision.observed_at.isoformat(),
                "entity_count": len(specs),
                "provenance_records": 1 + int(action_recorded),
            }


__all__ = ["RefineSpatialReconstructionTool"]
