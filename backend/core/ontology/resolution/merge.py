"""Merge commit helper for the entity resolution agent tool."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.core.ontology.resolution.support import (
    _emit_entity_lineage,
    _entity_name_supports_single_token_merge,
    _latest_source_materialization_id,
)

logger = logging.getLogger(__name__)


def commit_entity_merge(
    session,
    *,
    project_id: uuid.UUID,
    run_id: uuid.UUID | None,
    project_tenant_id: uuid.UUID | None,
    doc_uuid: uuid.UUID,
    doc_id: str,
    chunk_uuid: uuid.UUID,
    source_locator: dict[str, Any],
    merge_uuid: uuid.UUID,
    merge_id: str,
    name: str,
    etype: str,
    props: dict[str, Any],
    context: str,
    confidence: float,
    reasoning: str,
) -> dict[str, Any]:
    from backend.core.ops.audit import log_decision
    from backend.models.knowledge.entities import Entity
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.asset_contracts.service import resolve_entity_resolution_contract
    from backend.modules.ontology.document_projectors.entity import (
        DOCUMENT_ENTITY_PROJECTOR_KEY,
        document_entity_projector_id,
        document_entity_write_scope,
    )
    from backend.modules.ontology.identity_resolution.type_scope import same_rigid_family
    from backend.modules.ontology.projection.contract import (
        PROJECTION_RUN_STATUS_BLOCKED,
        complete_projection_run,
        mark_projection_stage,
        start_projection_run,
    )
    from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
    from backend.modules.ontology.source_entities.contributions import (
        document_entity_contribution_key,
        project_source_entity_contribution,
        upsert_source_entity_contribution,
    )

    existing = session.get(Entity, merge_uuid)
    if existing is None or existing.project_id != project_id:
        return {"error": f"Entity {merge_id} not found"}
    if existing.archived_at is not None:
        return {"error": f"Entity {merge_id} is archived and cannot be merged"}
    if existing.entity_type != etype and not same_rigid_family(
        session,
        tenant_id=existing.tenant_id or project_tenant_id,
        project_id=project_id,
        left_entity_type=etype,
        right_entity_type=existing.entity_type,
    ):
        # A merge across types is allowed within one rigid family (the
        # specialization / same-entity outcome), but blocked across families:
        # a saint-named person and a parish are distinct real-world things.
        return {
            "error": (
                f"Entity {merge_id} is a {existing.entity_type!r}, "
                f"but extracted entity {name!r} is a {etype!r} in a different "
                "type family; search the registry again or create a distinct entity."
            )
        }
    if not _entity_name_supports_single_token_merge(
        name=name,
        entity_type=etype,
        target=existing,
    ):
        return {
            "error": (
                f"Unsafe merge: one-token {etype} name {name!r} is not "
                f"supported by target {existing.canonical_name!r}. "
                "Search the registry again or create a distinct entity."
            )
        }
    projection_tenant_id = existing.tenant_id or project_tenant_id

    projection_run, projection_envelope = start_projection_run(
        session,
        tenant_id=projection_tenant_id,
        project_id=project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=doc_uuid,
        source_materialization_id=_latest_source_materialization_id(
            session,
            kind=AssetKind.DOCUMENT,
            asset_id=doc_uuid,
            tenant_id=projection_tenant_id,
        ),
        source_locator=source_locator,
        trigger_kind="agent_commit_entity",
        projector_id=document_entity_projector_id(doc_uuid),
        write_scope=document_entity_write_scope(doc_uuid),
        actor_id=None,
        confidence=confidence,
        metadata={
            "action": "merge",
            "entity_projector_key": DOCUMENT_ENTITY_PROJECTOR_KEY,
            "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
            "run_id": str(run_id) if run_id else None,
            "chunk_id": str(chunk_uuid),
        },
        stage_statuses={
            "entity_projection": {"status": "running"},
            "entity_resolution": {"status": "skipped"},
            "profile_consolidation": {"status": "skipped"},
            "deterministic_relationship_projection": {"status": "skipped"},
            "inferred_relationship_projection": {"status": "skipped"},
            "review_decisions": {"status": "skipped"},
            "graph_writes": {"status": "pending"},
            "stale_cleanup": {"status": "skipped"},
        },
    )
    contribution = upsert_source_entity_contribution(
        session,
        project_id=project_id,
        tenant_id=projection_tenant_id,
        contribution_key=document_entity_contribution_key(
            document_id=doc_uuid,
            chunk_id=chunk_uuid,
            entity_type=etype,
            name=name,
            context=context,
        ),
        extractor_id=DOCUMENT_ENTITY_PROJECTOR_KEY,
        entity_type=etype,
        entity_name=name,
        entity_properties=props,
        evidence_text=context,
        evidence_locator=source_locator,
        projection_envelope=projection_envelope,
    )
    resolution_contract = resolve_entity_resolution_contract(
        session,
        tenant_id=projection_tenant_id,
        project_id=project_id,
        entity_type=etype,
    )
    governed_llm_merge = resolution_contract is not None
    outcome = project_source_entity_contribution(
        session,
        contribution=contribution,
        merge_with_entity_id=None if governed_llm_merge else existing.id,
        force_create=governed_llm_merge,
        source_document_id=doc_uuid,
        confidence=confidence,
        emitter={"kind": "agent", "tool_name": "commit_entity"},
        projection_envelope=projection_envelope,
    )
    entity = outcome.entity
    resolution_details: dict[str, Any] = {
        "contract_id": str(resolution_contract.contract_id) if resolution_contract else None,
        "contract_version": resolution_contract.version if resolution_contract else None,
        "contract_source": resolution_contract.source if resolution_contract else None,
    }
    run_status = "completed"
    return_status = "merged"
    if governed_llm_merge and entity.id != existing.id:
        resolution_details["candidate_entity_id"] = str(existing.id)
        resolution_details["candidate_name"] = existing.canonical_name
        resolution_details["decision_status"] = "deferred_to_contract"
        return_status = "created"

    existing = entity
    if run_id is not None:
        log_decision(
            session,
            run_id,
            str(existing.id),
            "merge",
            details={
                "name": name,
                "canonical_name": existing.canonical_name,
                "entity_type": etype,
                "confidence": confidence,
                "merged_into": str(existing.id),
                "document_id": doc_id,
                "chunk_id": str(chunk_uuid),
            },
            reasoning=reasoning,
        )
        _emit_entity_lineage(
            session,
            run_id=run_id,
            entity_id=existing.id,
            document_id=doc_id,
            source_locator=source_locator,
            action="merge",
        )
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_projection",
        status="completed",
        details={
            "action": return_status,
            "entity_id": str(existing.id),
            "document_id": str(doc_uuid),
            "chunk_id": str(chunk_uuid),
        },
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
            "entity_id": str(existing.id),
            "action": return_status,
            "chunk_id": str(chunk_uuid),
            "resolution": resolution_details,
        },
    )
    session.commit()
    session.refresh(existing)

    logger.info(
        "Merged '%s' into '%s' (%.0f%% confidence: %s)",
        name,
        existing.canonical_name,
        confidence * 100,
        reasoning,
    )
    return {
        "status": return_status,
        "entity_id": str(existing.id),
        "canonical_name": existing.canonical_name,
        "mention_count": existing.mention_count,
        "resolution": resolution_details,
    }


__all__ = ["commit_entity_merge"]
