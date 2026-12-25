"""Create commit helper for the entity resolution agent tool."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.core.ontology.resolution.create_candidates import (
    plan_create_resolution_review,
)
from backend.core.ontology.resolution.support import (
    _emit_entity_lineage,
    _latest_source_materialization_id,
)

logger = logging.getLogger(__name__)


def commit_entity_create(
    session,
    *,
    project_id: uuid.UUID,
    run_id: uuid.UUID | None,
    project_tenant_id: uuid.UUID | None,
    doc_uuid: uuid.UUID,
    doc_id: str,
    chunk_uuid: uuid.UUID,
    source_locator: dict[str, Any],
    name: str,
    etype: str,
    props: dict[str, Any],
    context: str,
    confidence: float,
    reasoning: str,
    semantic_candidates: list[dict[str, Any]],
    semantic_error: str | None,
) -> dict[str, Any]:
    from backend.core.ops.audit import log_decision
    from backend.models.knowledge.entities import Entity
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.asset_contracts.service import (
        resolve_entity_resolution_contract,
    )
    from backend.modules.ontology.document_projectors.entity import (
        DOCUMENT_ENTITY_PROJECTOR_KEY,
        document_entity_projector_id,
        document_entity_write_scope,
    )
    from backend.modules.ontology.projection.contract import (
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

    create_review = plan_create_resolution_review(
        session,
        project_id=project_id,
        tenant_id=project_tenant_id,
        entity_type=etype,
        entity_name=name,
        semantic_candidates=semantic_candidates,
        semantic_error=semantic_error,
    )
    create_resolution_candidate_uuid = create_review.candidate_uuid
    create_resolution_candidate_reason = create_review.candidate_reason
    create_resolution_candidate_traces = create_review.candidate_traces
    create_resolution_semantic_error = create_review.semantic_error
    create_resolution_semantic_count = create_review.semantic_count
    create_resolution_direct_count = create_review.direct_count

    # Create new
    projection_run, projection_envelope = start_projection_run(
        session,
        tenant_id=project_tenant_id,
        project_id=project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=doc_uuid,
        source_materialization_id=_latest_source_materialization_id(
            session,
            kind=AssetKind.DOCUMENT,
            asset_id=doc_uuid,
            tenant_id=project_tenant_id,
        ),
        source_locator=source_locator,
        trigger_kind="agent_commit_entity",
        projector_id=document_entity_projector_id(doc_uuid),
        write_scope=document_entity_write_scope(doc_uuid),
        actor_id=None,
        confidence=confidence,
        metadata={
            "action": "create",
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
        tenant_id=project_tenant_id,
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
        tenant_id=project_tenant_id,
        project_id=project_id,
        entity_type=etype,
    )
    outcome = project_source_entity_contribution(
        session,
        contribution=contribution,
        source_document_id=doc_uuid,
        confidence=confidence,
        force_create=resolution_contract is not None,
        emitter={"kind": "agent", "tool_name": "commit_entity"},
        projection_envelope=projection_envelope,
    )
    entity = outcome.entity
    resolution_details = {
        "name": name,
        "entity_type": etype,
        "context": context,
        "document_id": str(doc_uuid),
        "chunk_id": str(chunk_uuid),
        "direct_candidate_count": create_resolution_direct_count,
        "semantic_candidate_count": create_resolution_semantic_count,
        "candidates": create_resolution_candidate_traces,
    }
    if create_resolution_semantic_error:
        resolution_details["semantic_candidate_error"] = create_resolution_semantic_error
    run_status = "completed"
    failure_summary = None
    if create_resolution_candidate_uuid is not None:
        from backend.core.ontology.agents.candidates import comparable_types_or_none

        candidate = session.get(Entity, create_resolution_candidate_uuid)
        comparable_types = comparable_types_or_none(
            session,
            tenant_id=project_tenant_id,
            project_id=project_id,
            entity_type=etype,
        )
        candidate_type_ok = candidate is not None and (
            candidate.entity_type == etype
            or (comparable_types is not None and candidate.entity_type in comparable_types)
        )
        if (
            candidate is not None
            and candidate.project_id == project_id
            and candidate.tenant_id == project_tenant_id
            and candidate_type_ok
            and candidate.archived_at is None
            and candidate.id != entity.id
        ):
            resolution_details.update(
                {
                    "decision_status": "deferred_to_contract",
                    "candidate_entity_id": str(candidate.id),
                    "candidate_name": candidate.canonical_name,
                    "contract_id": (
                        str(resolution_contract.contract_id) if resolution_contract else None
                    ),
                    "contract_version": (
                        resolution_contract.version if resolution_contract else None
                    ),
                    "contract_source": (
                        resolution_contract.source if resolution_contract else None
                    ),
                    "reason": create_resolution_candidate_reason,
                }
            )
    if run_id is not None:
        log_decision(
            session,
            run_id,
            str(entity.id),
            "create",
            details={
                "name": name,
                "entity_type": etype,
                "confidence": confidence,
                "document_id": doc_id,
                "chunk_id": str(chunk_uuid),
            },
            reasoning=reasoning,
        )
        _emit_entity_lineage(
            session,
            run_id=run_id,
            entity_id=entity.id,
            document_id=doc_id,
            source_locator=source_locator,
            action="create",
        )
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_projection",
        status="completed",
        details={
            "action": "create",
            "entity_id": str(entity.id),
            "document_id": str(doc_uuid),
            "chunk_id": str(chunk_uuid),
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_resolution",
        status="completed" if "candidate_entity_id" in resolution_details else "skipped",
        details=resolution_details
        if create_resolution_candidate_traces
        else {"reason": "no registry candidate proposed for this create"},
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="review_decisions",
        status="skipped",
        details=resolution_details
        if "candidate_entity_id" in resolution_details
        else {"reason": "no resolution decisions proposed"},
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="profile_consolidation",
        status="completed",
        details={"profiles_materialized": 1},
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
        failure_summary=failure_summary,
        metadata={
            "entity_id": str(entity.id),
            "action": "create",
            "chunk_id": str(chunk_uuid),
            "resolution": resolution_details,
        },
    )
    session.commit()
    session.refresh(entity)

    logger.info(
        "Created entity '%s' (%s) (%.0f%% confidence: %s)",
        name,
        etype,
        confidence * 100,
        reasoning,
    )
    return {
        "status": "created",
        "entity_id": str(entity.id),
        "canonical_name": entity.canonical_name,
        "resolution": resolution_details,
    }


__all__ = ["commit_entity_create"]
