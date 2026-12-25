"""Projection-run bookkeeping for document entity extraction."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Mapping

from backend.core.ontology.extraction.single_pass import SINGLE_PASS_EXTRACTOR_KIND

if TYPE_CHECKING:
    from backend.core.ontology.extraction.resolution_dispatch import ResolutionDispatchSummary
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.types import OntologyAssetContract
from backend.modules.ontology.document_projectors.entity import (
    DOCUMENT_ENTITY_PROJECTOR_KEY,
    document_entity_projector_id,
    document_entity_write_scope,
)
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_BLOCKED,
    PROJECTION_RUN_STATUS_COMPLETED,
    PROJECTION_RUN_STATUS_FAILED,
    ProjectionEnvelope,
    complete_projection_run,
    mark_projection_stage,
    start_projection_run,
)
from backend.modules.ontology.projection.runner import (
    CONTEXT_ONTOLOGY_CONTRACT_MODE,
    CONTEXT_ONTOLOGY_CONTRACT_STATUS,
    CONTEXT_POLICY_ID,
    CONTEXT_POLICY_MODE,
    CONTEXT_POLICY_STAGE_ORDER,
    CONTEXT_TRIGGER_KIND,
    PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
    PROJECTION_STAGE_ENTITY,
    PROJECTION_STAGE_ENTITY_RESOLUTION,
    PROJECTION_STAGE_GRAPH_WRITES,
    PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
    PROJECTION_STAGE_PROFILE,
    PROJECTION_STAGE_REVIEW,
    PROJECTION_STAGE_STALE_CLEANUP,
    default_projection_stage_statuses,
)
from backend.modules.ontology.projection.stamping import stamp_projection_run_funnel


def document_resume_key(
    *,
    project_id: uuid.UUID,
    chunks: list[dict],
    document_id: uuid.UUID | str | None = None,
) -> str:
    resolved_document_id = str(document_id or "")
    for chunk in chunks:
        raw = chunk.get("document_id")
        if raw and not resolved_document_id:
            resolved_document_id = str(raw)
            break
    return f"{project_id}:document:{resolved_document_id or 'unknown'}"


def start_document_entity_projection_run(
    session: Any,
    *,
    document: Any,
    safe_title: str,
    chunks: list[dict],
    cleanup: dict[str, int],
    trigger_metadata: Mapping[str, Any],
    admitted_contract: OntologyAssetContract | None = None,
) -> tuple[Any, ProjectionEnvelope]:
    """Open THE one projection run for a document extraction pass.

    Returns the run and its write envelope; the envelope is threaded through
    ``resolve_single_pass_document`` so every graph write lands on this run
    (no second per-document run is ever opened)."""

    # The project is the tenant authority: legacy documents predate tenancy
    # (NULL tenant_id), and every graph write under this envelope is stamped
    # with the project tenant, so the run/envelope must match it.
    from backend.models.documents.documents import document_parent_tenant_id

    tenant_id = document_parent_tenant_id(session, document)
    projection_run, projection_envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=document.project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        source_materialization_id=_latest_source_materialization_id(
            session,
            asset_id=document.id,
            tenant_id=tenant_id,
        ),
        trigger_kind=str(trigger_metadata.get(CONTEXT_TRIGGER_KIND) or "asset:entities"),
        projector_id=document_entity_projector_id(document.id),
        write_scope=document_entity_write_scope(document.id),
        actor_id=None,
        metadata={
            "entity_projector_key": DOCUMENT_ENTITY_PROJECTOR_KEY,
            "document_title": safe_title,
            "chunk_count": len(chunks),
            "cleanup": cleanup,
            "resolver": SINGLE_PASS_EXTRACTOR_KIND,
            "resume_key": document_resume_key(
                project_id=document.project_id,
                document_id=document.id,
                chunks=chunks,
            ),
            "ontology_contract": admitted_contract.to_dict() if admitted_contract else None,
            "ontology_contract_mode": admitted_contract.mode
            if admitted_contract
            else trigger_metadata.get(CONTEXT_ONTOLOGY_CONTRACT_MODE),
            "ontology_contract_status": admitted_contract.status
            if admitted_contract
            else trigger_metadata.get(CONTEXT_ONTOLOGY_CONTRACT_STATUS),
            "projection_policy_id": trigger_metadata.get(CONTEXT_POLICY_ID),
            "projection_policy_mode": trigger_metadata.get(CONTEXT_POLICY_MODE),
            "projection_stage_order": list(trigger_metadata.get(CONTEXT_POLICY_STAGE_ORDER) or []),
        },
        stage_statuses=default_projection_stage_statuses(),
    )
    return projection_run, projection_envelope


def record_document_entity_progress(
    session: Any,
    projection_run: Any,
    *,
    chunks_done: int,
    total_chunks: int,
    entity_count: int,
) -> None:
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY,
        status="running",
        details={
            "chunks_processed": min(chunks_done, total_chunks),
            "total_chunks": total_chunks,
            "entities_seen": entity_count,
        },
    )
    session.commit()


def finish_document_entity_projection_run(
    session: Any,
    projection_run: Any,
    *,
    status: str,
    entity_details: dict[str, Any],
    graph_details: dict[str, Any],
    metadata: dict[str, Any],
    resolution_summary: ResolutionDispatchSummary | None = None,
    funnel: Mapping[str, Any] | None = None,
) -> None:
    failed_batches = entity_details.get("failed_batches") or []
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY,
        status="completed" if not failed_batches else "partial",
        details=entity_details,
    )
    # The learned resolution engine is dispatched per touched entity type after
    # extraction. ``resolution_summary`` (a ResolutionDispatchSummary) carries the
    # per-type 3-band outcome + resolver/revision ids for the dashboard; None means
    # no entities were extracted to resolve (e.g. the no-chunks fast path).
    if resolution_summary is None:
        resolution_stage_status = "skipped"
        resolution_stage_details: dict[str, Any] = {"reason": "no entities extracted to resolve"}
    else:
        resolution_stage_status = resolution_summary.stage_status()
        resolution_stage_details = resolution_summary.to_stage_details()
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY_RESOLUTION,
        status=resolution_stage_status,
        details=resolution_stage_details,
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_PROFILE,
        status="skipped",
        details={"reason": "document entity profiles are refreshed by contribution commits"},
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
        status="skipped",
        details={"reason": "document entity extraction does not run deterministic relationships"},
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
        status="completed",
        details=graph_details,
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_REVIEW,
        status="completed" if not failed_batches else "partial",
        details={
            "failed_batches": len(failed_batches),
            "reason": "single-pass extraction may emit partial batches without blocking",
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_GRAPH_WRITES,
        status="completed",
        details={
            "entities_created": entity_details.get("entities_created", 0),
            "entities_merged": entity_details.get("entities_merged", 0),
            **graph_details,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_STALE_CLEANUP,
        status="completed",
        details=metadata.get("cleanup") or {},
    )
    # Persist the extraction funnel with the run: the full dict in metadata
    # (drops, denials, extraction state, notes) and the integer stages on the
    # dedicated columns for lists and project-level aggregates.
    if funnel:
        metadata = {**metadata, "funnel": dict(funnel)}
        stamp_projection_run_funnel(projection_run, funnel)
    complete_projection_run(session, projection_run, status=status, metadata=metadata)


def fail_document_entity_projection_run(
    session: Any,
    projection_run: Any,
    *,
    cleanup: dict[str, int],
    message: str,
) -> None:
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY,
        status="failed",
        details={"error": message[:500]},
    )
    for stage in (
        PROJECTION_STAGE_ENTITY_RESOLUTION,
        PROJECTION_STAGE_PROFILE,
        PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
        PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
        PROJECTION_STAGE_REVIEW,
        PROJECTION_STAGE_GRAPH_WRITES,
    ):
        mark_projection_stage(
            session,
            projection_run,
            stage=stage,
            status="skipped",
            details={"reason": "document entity extraction failed"},
        )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_STALE_CLEANUP,
        status="completed",
        details=cleanup,
    )
    complete_projection_run(
        session,
        projection_run,
        status=PROJECTION_RUN_STATUS_FAILED,
        failure_summary=message[:500],
        metadata={"cleanup": cleanup},
    )
    session.commit()


#: The review-stage status of a run whose extraction waits for a reviewer;
#: the extraction coverage reads a blocked run with it as ``needs_review``.
REVIEW_STAGE_NEEDS_REVIEW = "needs_review"


def hold_document_entity_projection_run(
    session: Any,
    projection_run: Any,
    *,
    review_id: str,
    records: int,
    relations: int,
    metadata: dict[str, Any],
) -> None:
    """Close the run of an extraction held for review.

    The extraction completed, nothing was written, and the review stage waits
    on a reviewer: the run ends ``blocked`` with its review stage
    ``needs_review``, which the Extraction section shows as needing review."""

    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY,
        status="completed",
        details={"records_extracted": records, "relations_extracted": relations},
    )
    for stage in (
        PROJECTION_STAGE_ENTITY_RESOLUTION,
        PROJECTION_STAGE_PROFILE,
        PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
        PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
        PROJECTION_STAGE_GRAPH_WRITES,
        PROJECTION_STAGE_STALE_CLEANUP,
    ):
        mark_projection_stage(
            session,
            projection_run,
            stage=stage,
            status="skipped",
            details={"reason": "extraction held for review"},
        )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_REVIEW,
        status=REVIEW_STAGE_NEEDS_REVIEW,
        details={"needs_review": 1, "extraction_review_id": review_id},
    )
    complete_projection_run(
        session,
        projection_run,
        status=PROJECTION_RUN_STATUS_BLOCKED,
        failure_summary="Extracted entities and relationships are held for review.",
        metadata={**metadata, "extraction_review_id": review_id},
    )


def record_extraction_review_decision(
    session: Any,
    projection_run: Any,
    *,
    decision: str,
    decided_by: uuid.UUID | None,
    decision_run_id: uuid.UUID | None,
) -> None:
    """Close the review stage of a held run with the reviewer's decision.

    The held run stops reading as needing review; an accepted extraction's
    graph writes live on ``decision_run_id``."""

    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_REVIEW,
        status="completed",
        details={
            "decision": decision,
            "decided_by": str(decided_by) if decided_by is not None else None,
            "decision_run_id": str(decision_run_id) if decision_run_id is not None else None,
        },
    )
    complete_projection_run(
        session,
        projection_run,
        status=PROJECTION_RUN_STATUS_COMPLETED,
        metadata={"extraction_review_decision": decision},
    )


def _latest_source_materialization_id(
    session: Any,
    *,
    asset_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> uuid.UUID | None:
    from backend.modules.lineage import latest_materialization

    materialization = latest_materialization(
        session,
        asset_kind=AssetKind.DOCUMENT,
        asset_id=asset_id,
        tenant_id=tenant_id,
    )
    return materialization.id if materialization is not None else None


__all__ = [
    "document_resume_key",
    "fail_document_entity_projection_run",
    "finish_document_entity_projection_run",
    "hold_document_entity_projection_run",
    "record_extraction_review_decision",
    "record_document_entity_progress",
    "start_document_entity_projection_run",
]
