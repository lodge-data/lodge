"""Relationship commit tool for the entity resolution agent."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.core.agent.contracts import Tool

logger = logging.getLogger(__name__)


def _latest_source_materialization_id(session, *, kind, asset_id: uuid.UUID, tenant_id):
    from backend.modules.lineage import latest_materialization

    materialization = latest_materialization(
        session,
        asset_kind=kind,
        asset_id=asset_id,
        tenant_id=tenant_id,
    )
    return materialization.id if materialization is not None else None


class CommitRelationshipTool(Tool):
    """Commit a relationship between two entities in the knowledge graph."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        run_id: uuid.UUID | None = None,
        document_id: uuid.UUID | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._run_id = run_id
        self._document_id = document_id

    def name(self) -> str:
        return "commit_relationship"

    def schema(self) -> dict:
        return {
            "name": "commit_relationship",
            "description": (
                "Create a relationship between two entities. Use entity IDs "
                "returned from previous commit_entity calls. Relationships are "
                "directional (from -> to). Duplicates are automatically skipped."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "from_entity_id": {
                        "type": "string",
                        "description": "UUID of the source entity",
                    },
                    "to_entity_id": {
                        "type": "string",
                        "description": "UUID of the target entity",
                    },
                    "relationship_type": {
                        "type": "string",
                        "description": (
                            "Type of relationship (works_at, located_in, "
                            "participated_in, affiliated_with, related_to, etc.)"
                        ),
                    },
                    "properties": {
                        "type": "object",
                        "description": "Additional properties (context, strength)",
                    },
                    "reasoning": {
                        "type": "string",
                        "description": "Why this relationship exists",
                    },
                },
                "required": ["from_entity_id", "to_entity_id", "relationship_type"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        from backend.core.ops.audit import log_decision
        from backend.models.knowledge.entities import Entity
        from backend.models.projects.projects import get_project_tenant_id
        from backend.modules.assets import AssetKind
        from backend.modules.ontology.document_projectors.relationship import (
            DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
            document_relationship_projector_id,
            document_relationship_write_scope,
            project_document_declared_relationship,
        )
        from backend.modules.ontology.projection.contract import (
            complete_projection_run,
            mark_projection_stage,
            start_projection_run,
        )
        from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER

        from_id = tool_input.get("from_entity_id", "")
        to_id = tool_input.get("to_entity_id", "")
        rel_type = tool_input.get("relationship_type", "").strip().lower()
        props = tool_input.get("properties", {})
        reasoning = tool_input.get("reasoning", "")

        if not from_id or not to_id or not rel_type:
            return {"error": "from_entity_id, to_entity_id, and relationship_type are required"}
        if self._document_id is None:
            return {"error": "document_id is required for ontology relationship writes"}

        try:
            from_uuid = uuid.UUID(from_id)
            to_uuid = uuid.UUID(to_id)
        except ValueError:
            return {"error": f"Invalid UUID: from={from_id!r} to={to_id!r}"}

        with self._session_factory() as session:
            from_entity = session.get(Entity, from_uuid)
            to_entity = session.get(Entity, to_uuid)

            if from_entity is None or from_entity.project_id != self._project_id:
                return {"error": f"Source entity {from_id} not found"}
            if to_entity is None or to_entity.project_id != self._project_id:
                return {"error": f"Target entity {to_id} not found"}
            if (
                from_entity.tenant_id is not None
                and to_entity.tenant_id is not None
                and from_entity.tenant_id != to_entity.tenant_id
            ):
                return {"error": "entities belong to different tenants"}

            if reasoning:
                props["reasoning"] = reasoning

            project_tenant_id = get_project_tenant_id(session, self._project_id)
            relationship_tenant_id = (
                from_entity.tenant_id or to_entity.tenant_id or project_tenant_id
            )
            projection_run, projection_envelope = start_projection_run(
                session,
                tenant_id=relationship_tenant_id,
                project_id=self._project_id,
                source_asset_kind=AssetKind.DOCUMENT,
                source_asset_id=self._document_id,
                source_materialization_id=_latest_source_materialization_id(
                    session,
                    kind=AssetKind.DOCUMENT,
                    asset_id=self._document_id,
                    tenant_id=relationship_tenant_id,
                ),
                trigger_kind="agent_commit_relationship",
                projector_id=document_relationship_projector_id(self._document_id),
                write_scope=document_relationship_write_scope(self._document_id),
                metadata={
                    "deterministic_relationship_projector_key": (
                        DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY
                    ),
                    "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
                    "run_id": str(self._run_id) if self._run_id else None,
                },
                stage_statuses={
                    "entity_projection": {"status": "skipped"},
                    "entity_resolution": {"status": "skipped"},
                    "profile_consolidation": {"status": "skipped"},
                    "deterministic_relationship_projection": {"status": "running"},
                    "inferred_relationship_projection": {"status": "skipped"},
                    "review_decisions": {"status": "skipped"},
                    "graph_writes": {"status": "pending"},
                    "stale_cleanup": {"status": "skipped"},
                },
            )
            projected = project_document_declared_relationship(
                session,
                project_id=self._project_id,
                from_entity_id=from_uuid,
                to_entity_id=to_uuid,
                relationship_type=rel_type,
                relationship_properties=props,
                evidence_summary=reasoning or props.get("context"),
                projection_envelope=projection_envelope,
            )
            rel = projected.relationship
            from backend.core.ontology.provenance.contributions import (
                record_relationship_document_contribution,
            )
            from backend.core.ontology.provenance.properties import (
                record_relationship_property_provenance,
            )

            contribution = record_relationship_document_contribution(
                session,
                project_id=self._project_id,
                document_id=self._document_id,
                relationship_id=rel.id,
                tenant_id=relationship_tenant_id,
                projection_envelope=projection_envelope,
            )
            if self._document_id is not None:
                relationship_values = {"relationship_type": rel_type, **props}
                for property_name, value in relationship_values.items():
                    if value in (None, ""):
                        continue
                    record_relationship_property_provenance(
                        session,
                        project_id=self._project_id,
                        entity_id=from_uuid,
                        relationship_id=rel.id,
                        property_name=property_name,
                        value=value,
                        source_kind=AssetKind.DOCUMENT,
                        source_id=self._document_id,
                        tenant_id=relationship_tenant_id,
                        document_id=self._document_id,
                        entity_document_contribution_id=(
                            contribution.id if contribution is not None else None
                        ),
                        emitter={"kind": "agent", "tool_name": "commit_relationship"},
                        projection_envelope=projection_envelope,
                    )
            if self._run_id is not None:
                log_decision(
                    session,
                    self._run_id,
                    str(rel.id),
                    "relationship",
                    details={
                        "from_name": from_entity.canonical_name,
                        "to_name": to_entity.canonical_name,
                        "relationship_type": rel_type,
                    },
                    reasoning=reasoning,
                )
            mark_projection_stage(
                session,
                projection_run,
                stage="deterministic_relationship_projection",
                status="completed",
                details={"relationship_id": str(rel.id), "relationship_type": rel_type},
            )
            mark_projection_stage(
                session,
                projection_run,
                stage="graph_writes",
                status="completed",
                details={"entities": 0, "relationships": 1},
            )
            complete_projection_run(
                session,
                projection_run,
                metadata={"relationship_id": str(rel.id), "relationship_type": rel_type},
            )
            session.commit()

            logger.info(
                "Relationship: %s -[%s]-> %s",
                from_entity.canonical_name,
                rel_type,
                to_entity.canonical_name,
            )
            return {
                "status": "created",
                "relationship_id": str(rel.id),
                "from": from_entity.canonical_name,
                "to": to_entity.canonical_name,
                "type": rel_type,
            }
