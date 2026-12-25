"""Commit tool for tabular ontology agent entity projections."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Mapping

from backend.core.agent.contracts import Tool
from backend.modules.assets import AssetKind

logger = logging.getLogger(__name__)


class CommitTabularEntityTool(Tool):
    """Commit a DataTable-row entity extraction with row-level provenance."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        datatable_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        row_locators: Mapping[str, Mapping[str, Any]],
        run_id: uuid.UUID | None = None,
        execution: Any = None,
        parent_projection_run_id: uuid.UUID | None = None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._datatable_id = datatable_id
        self._tenant_id = tenant_id
        self._row_locators = {str(key): dict(value) for key, value in row_locators.items()}
        self._run_id = run_id
        self._execution = execution
        self._parent_projection_run_id = parent_projection_run_id

    def name(self) -> str:
        return "commit_entity"

    def schema(self) -> dict:
        return {
            "name": "commit_entity",
            "description": (
                "Commit an entity extracted from a DataTable row. Use row_key from "
                "the prompt so Lodge can attach row-level provenance."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["create", "merge"],
                        "description": "create = new entity, merge = same as existing",
                    },
                    "row_key": {
                        "type": "string",
                        "description": "The row_key shown above the source row.",
                    },
                    "name": {"type": "string", "description": "Entity name"},
                    "type": {"type": "string", "description": "Entity type"},
                    "properties": {
                        "type": "object",
                        "description": "Structured properties extracted from the row",
                    },
                    "context": {
                        "type": "string",
                        "description": "Relevant row text or evidence for this entity",
                    },
                    "merge_with_id": {
                        "type": "string",
                        "description": "UUID of existing entity when action=merge",
                    },
                    "confidence": {
                        "type": "number",
                        "description": "Confidence in this decision (0.0-1.0)",
                    },
                    "reasoning": {
                        "type": "string",
                        "description": "Brief explanation for the decision",
                    },
                },
                "required": ["action", "row_key", "name", "type"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> dict[str, Any]:
        from backend.models.knowledge.entities import Entity
        from backend.modules.ontology.asset_contracts.service import (
            resolve_entity_resolution_contract,
        )
        from backend.modules.ontology.projection.contract import (
            PROJECTION_RUN_STATUS_BLOCKED,
            complete_projection_run,
            mark_projection_stage,
            start_projection_run,
        )
        from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
        from backend.modules.ontology.source_entities.contributions import (
            project_source_entity_contribution,
            upsert_source_entity_contribution,
        )
        from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
            TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
            tabular_agent_entity_projector_id,
            tabular_agent_entity_write_scope,
        )

        action = str(tool_input.get("action") or "create")
        row_key = str(tool_input.get("row_key") or "").strip()
        name = str(tool_input.get("name") or "").strip()
        entity_type = str(tool_input.get("type") or "").strip().lower()
        properties = dict(tool_input.get("properties") or {})
        context = str(tool_input.get("context") or "")
        merge_with_id = tool_input.get("merge_with_id")
        confidence = float(tool_input.get("confidence") or 0.0)

        if not row_key or row_key not in self._row_locators:
            return {"error": f"row_key {row_key!r} was not in the current row batch"}
        if not name or not entity_type:
            return {"error": "name and type are required"}

        with self._session_factory() as session:
            if self._execution:
                self._execution.guard(session)
            merge_target: Entity | None = None
            if action == "merge":
                try:
                    merge_uuid = uuid.UUID(str(merge_with_id or ""))
                except ValueError:
                    return {"error": "merge_with_id must be a valid entity UUID"}
                merge_target = session.get(Entity, merge_uuid)
                if merge_target is None or merge_target.project_id != self._project_id:
                    return {"error": f"Entity {merge_with_id} not found"}
                if merge_target.archived_at is not None:
                    return {"error": f"Entity {merge_with_id} is archived and cannot be merged"}
                if merge_target.tenant_id != self._tenant_id:
                    return {"error": "merge target belongs to another tenant"}

            row_locator = dict(self._row_locators[row_key])
            projector_id = tabular_agent_entity_projector_id(self._datatable_id)
            write_scope = tabular_agent_entity_write_scope(self._datatable_id)
            projection_run, projection_envelope = start_projection_run(
                session,
                tenant_id=self._tenant_id,
                project_id=self._project_id,
                source_asset_kind=AssetKind.DATATABLE,
                source_asset_id=self._datatable_id,
                source_materialization_id=self._source_materialization_id(session, row_locator),
                source_locator=row_locator,
                trigger_kind="agent_commit_entity",
                projector_id=projector_id,
                write_scope=write_scope,
                actor_id=None,
                confidence=confidence,
                metadata={
                    **(self._execution.metadata() if self._execution else {}),
                    "action": action,
                    "entity_projector_key": TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
                    "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
                    "run_id": str(self._run_id) if self._run_id else None,
                    "row_key": row_key,
                    "parent_projection_run_id": str(self._parent_projection_run_id)
                    if self._parent_projection_run_id
                    else None,
                },
                stage_statuses={
                    "entity_projection": {"status": "running"},
                    "entity_resolution": {"status": "pending"},
                    "profile_consolidation": {"status": "skipped"},
                    "deterministic_relationship_projection": {"status": "skipped"},
                    "inferred_relationship_projection": {"status": "skipped"},
                    "review_decisions": {"status": "pending"},
                    "graph_writes": {"status": "pending"},
                    "stale_cleanup": {"status": "skipped"},
                },
            )
            contribution = upsert_source_entity_contribution(
                session,
                project_id=self._project_id,
                tenant_id=self._tenant_id,
                contribution_key=_tabular_agent_entity_contribution_key(
                    datatable_id=self._datatable_id,
                    row_key=row_key,
                    entity_type=entity_type,
                    name=name,
                    context=context,
                ),
                extractor_id=TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
                entity_type=entity_type,
                entity_name=name,
                entity_properties=properties,
                evidence_text=context,
                evidence_locator=row_locator,
                projection_envelope=projection_envelope,
            )
            resolution_contract = resolve_entity_resolution_contract(
                session,
                tenant_id=self._tenant_id,
                project_id=self._project_id,
                entity_type=entity_type,
            )
            governed_llm_merge = merge_target is not None and resolution_contract is not None
            outcome = project_source_entity_contribution(
                session,
                contribution=contribution,
                merge_with_entity_id=(
                    None
                    if resolution_contract is not None
                    else (merge_target.id if merge_target is not None else None)
                ),
                force_create=resolution_contract is not None,
                confidence=confidence,
                emitter={"kind": "agent", "tool_name": "commit_entity"},
                projection_envelope=projection_envelope,
            )
            entity = outcome.entity
            run_status = "completed"
            if outcome.reused:
                return_status = "reused"
            elif outcome.merged or merge_target is not None:
                return_status = "merged"
            else:
                return_status = "created"
            resolution_details: dict[str, Any] = {
                "contract_id": (
                    str(resolution_contract.contract_id) if resolution_contract else None
                ),
                "contract_version": (resolution_contract.version if resolution_contract else None),
                "contract_source": resolution_contract.source if resolution_contract else None,
            }

            if governed_llm_merge and merge_target is not None and entity.id != merge_target.id:
                resolution_details["candidate_entity_id"] = str(merge_target.id)
                resolution_details["candidate_name"] = merge_target.canonical_name
                resolution_details["decision_status"] = "deferred_to_contract"
                return_status = "created"

            mark_projection_stage(
                session,
                projection_run,
                stage="entity_projection",
                status="completed",
                details={"action": return_status, "entity_id": str(entity.id), "row_key": row_key},
            )
            mark_projection_stage(
                session,
                projection_run,
                stage="entity_resolution",
                status="blocked" if run_status == PROJECTION_RUN_STATUS_BLOCKED else "completed",
                details=resolution_details,
            )
            mark_projection_stage(
                session,
                projection_run,
                stage="review_decisions",
                status="pending" if run_status == PROJECTION_RUN_STATUS_BLOCKED else "completed",
                details=resolution_details,
            )
            mark_projection_stage(
                session,
                projection_run,
                stage="graph_writes",
                status="completed",
                details={"entities": 1, "relationships": 0},
            )
            complete_projection_run(
                session,
                projection_run,
                status=run_status,
                failure_summary=(
                    "Entity resolution decision needs review"
                    if run_status == PROJECTION_RUN_STATUS_BLOCKED
                    else None
                ),
                metadata={
                    "entity_id": str(entity.id),
                    "action": return_status,
                    "row_key": row_key,
                    "resolution": resolution_details,
                },
            )
            _emit_tabular_agent_entity_lineage(
                session,
                datatable_id=self._datatable_id,
                entity_id=entity.id,
                row_locator=row_locator,
                tenant_id=self._tenant_id,
                projector_id=projector_id,
            )
            if self._execution:
                self._execution.guard(session, lock=True)
            session.commit()
            session.refresh(entity)
            return {
                "status": return_status,
                "entity_id": str(entity.id),
                "canonical_name": entity.canonical_name,
                "row_key": row_key,
                "contribution_id": str(contribution.id),
                "contribution_key": contribution.contribution_key,
                "resolution": resolution_details,
                "needs_review": run_status == PROJECTION_RUN_STATUS_BLOCKED,
                "projection_run_status": run_status,
            }

    def _source_materialization_id(self, session, locator):
        if self._parent_projection_run_id is None:
            return _latest_source_materialization_id(
                session,
                kind=AssetKind.DATATABLE,
                asset_id=self._datatable_id,
                tenant_id=self._tenant_id,
            )
        from backend.models.knowledge.ontology_projections import OntologyProjectionRun

        parent = session.get(OntologyProjectionRun, self._parent_projection_run_id)
        if (
            parent is None
            or parent.status != "running"
            or parent.project_id != self._project_id
            or parent.tenant_id != self._tenant_id
            or parent.source_asset_id != self._datatable_id
            or parent.source_asset_kind != AssetKind.DATATABLE.value
            or (parent.metadata_json or {}).get("source_transaction_id")
            != locator.get("transaction_id")
        ):
            raise ValueError("Row evidence does not match its parent projection snapshot")
        return parent.source_materialization_id


def _tabular_agent_entity_contribution_key(
    *,
    datatable_id: uuid.UUID,
    row_key: str,
    entity_type: str,
    name: str,
    context: str,
) -> str:
    import hashlib
    import json

    payload = {
        "datatable_id": str(datatable_id),
        "row_key": row_key,
        "entity_type": entity_type,
        "name": name,
        "context": context,
    }
    serialized = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return "tabular-agent:" + hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _latest_source_materialization_id(session, *, kind, asset_id: uuid.UUID, tenant_id):
    from backend.modules.lineage import latest_materialization

    materialization = latest_materialization(
        session,
        asset_kind=kind,
        asset_id=asset_id,
        tenant_id=tenant_id,
    )
    return materialization.id if materialization is not None else None


def _emit_tabular_agent_entity_lineage(
    session,
    *,
    datatable_id: uuid.UUID,
    entity_id: uuid.UUID,
    row_locator: Mapping[str, Any],
    tenant_id: uuid.UUID | None,
    projector_id: str,
) -> None:
    from backend.modules.lineage import record_edge

    with session.begin_nested():
        record_edge(
            session,
            upstream_kind=AssetKind.DATATABLE,
            upstream_id=datatable_id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=entity_id,
            edge_type="produces",
            tenant_id=tenant_id,
            locator=dict(row_locator),
            edge_metadata={"projector_id": projector_id},
        )


__all__ = ["CommitTabularEntityTool"]
