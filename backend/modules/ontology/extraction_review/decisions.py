"""Accept or reject a held document extraction.

Accepting persists the reviewed items through the same
``persist_document_extraction`` the extractor calls when nothing is held, with
the scope recorded at hold time, under a projection run that names the
reviewer. The document's previous contribution is removed first, exactly as an
unheld re-extraction removes it. Rejecting writes nothing to the graph.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.ontology.extraction.single_pass_citations import EvidenceLocator
from backend.core.ontology.extraction.single_pass_orchestration import (
    persist_document_extraction,
)
from backend.core.ontology.extraction.single_pass_shared import (
    SINGLE_PASS_EXTRACTOR_KIND,
    assemble_document_text,
)
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.knowledge.ontology_extraction_reviews import (
    EXTRACTION_REVIEW_ACCEPTED,
    EXTRACTION_REVIEW_PARTIALLY_ACCEPTED,
    EXTRACTION_REVIEW_PENDING,
    EXTRACTION_REVIEW_REJECTED,
    OntologyExtractionReview,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.asset_graph.assets.entity_resolver_chunks import (
    resolver_chunks_for_document,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_entity_projection_runs import (
    record_extraction_review_decision,
)
from backend.modules.ontology.document_projectors.entity import (
    document_entity_projector_id,
    document_entity_write_scope,
)
from backend.modules.ontology.extraction_review.hold import held_run, lock_document_reviews
from backend.modules.ontology.extraction_review.items import (
    filter_extraction,
    validate_item_keys,
)
from backend.modules.ontology.foundry.records import DocumentExtraction
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_COMPLETED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.projection.stamping import stamp_projection_run_funnel

#: ``trigger_kind`` of the projection run that writes an accepted extraction.
EXTRACTION_REVIEW_ACCEPT_TRIGGER = "extraction_review_accept"


class ExtractionReviewNotFoundError(LookupError):
    """The review does not exist in the caller's scope."""


class ExtractionReviewConflictError(RuntimeError):
    """The review was already decided or superseded."""


@dataclass
class ResolutionQueueOutcome:
    """Resolution runs requested for the entity types an acceptance touched."""

    queued_run_ids: list[uuid.UUID] = field(default_factory=list)
    already_active_contract_ids: list[uuid.UUID] = field(default_factory=list)
    not_queued: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "queued_run_ids": [str(run_id) for run_id in self.queued_run_ids],
            "already_active_contract_ids": [
                str(contract_id) for contract_id in self.already_active_contract_ids
            ],
            "not_queued": list(self.not_queued),
        }


def evidence_locator_for_document(session: Session, document: Document) -> EvidenceLocator:
    """The locator ``resolve_single_pass_document`` builds for this document:
    the same filtered prose chunks, and page text loaded on demand."""

    from backend.modules.document_citations.page_text import load_document_pages

    chunks = resolver_chunks_for_document(session, document).chunks

    def _page_texts(pages: tuple[int, ...]) -> dict[int, str]:
        loaded = load_document_pages(session, document_id=document.id, page_numbers=pages)
        return {number: page.text for number, page in loaded.items()}

    return EvidenceLocator(assemble_document_text(chunks), _page_texts)


def pending_review_for_decision(session: Session, review_id: uuid.UUID) -> OntologyExtractionReview:
    """The review, locked against a concurrent hold or decision, still pending."""

    review = session.get(OntologyExtractionReview, review_id)
    if review is None:
        raise ExtractionReviewNotFoundError("extraction review not found")
    lock_document_reviews(session, review.document_id)
    session.refresh(review)
    if review.status != EXTRACTION_REVIEW_PENDING:
        raise ExtractionReviewConflictError(f"extraction review is already {review.status}")
    return review


def _resolution_contract_ids(
    session: Session, review: OntologyExtractionReview, entity_types: list[str]
) -> set[uuid.UUID]:
    """Contracts that resolve the touched types, as extraction would dispatch."""

    from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
    from backend.modules.ontology.asset_contracts.types import (
        ENTITY_RESOLUTION_CONTRACT_WILDCARD,
    )

    if not entity_types:
        return set()
    contract = compile_ontology_contract(
        session,
        project_id=review.project_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=review.document_id,
        target_asset_key="entities",
    )
    contracts = contract.resolution_contracts or {}
    found = (
        contracts.get(entity_type) or contracts.get(ENTITY_RESOLUTION_CONTRACT_WILDCARD)
        for entity_type in entity_types
    )
    return {resolution.contract_id for resolution in found if resolution is not None}


def accept_extraction_review(
    session: Session,
    review: OntologyExtractionReview,
    *,
    actor_id: uuid.UUID | None,
    exclude: list[str],
    note: str | None,
) -> set[uuid.UUID]:
    """Persist the review's non-excluded items and record the decision.

    ``review`` must come from ``pending_review_for_decision``. Returns the
    resolution contracts covering the entity types the acceptance wrote, for
    the caller to queue once per request. The caller commits."""

    from backend.core.ontology.provenance.contributions import (
        cleanup_document_entity_contributions,
    )
    from backend.modules.ontology.vocabulary_resolution import project_type_embedding_context

    document = session.get(Document, review.document_id)
    if document is None:
        raise ExtractionReviewNotFoundError("the reviewed document no longer exists")
    extraction = DocumentExtraction.model_validate(review.extraction)
    excluded = validate_item_keys(extraction, exclude)
    reviewed = filter_extraction(extraction, set(excluded))
    held = held_run(session, review)
    cleanup = cleanup_document_entity_contributions(
        session,
        project_id=review.project_id,
        document_id=review.document_id,
        tenant_id=review.tenant_id,
    )
    run, envelope = start_projection_run(
        session,
        project_id=review.project_id,
        tenant_id=review.tenant_id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=review.document_id,
        source_materialization_id=(
            held.source_materialization_id if held is not None else None
        ),
        trigger_kind=EXTRACTION_REVIEW_ACCEPT_TRIGGER,
        projector_id=document_entity_projector_id(review.document_id),
        write_scope=document_entity_write_scope(review.document_id),
        actor_id=actor_id,
        metadata={
            "extractor": SINGLE_PASS_EXTRACTOR_KIND,
            "model": str(review.extractor.get("model", "")),
            "prompt_version": str(review.extractor.get("prompt_version", "")),
            "extraction_review_id": str(review.id),
            "held_projection_run_id": (
                str(review.projection_run_id) if review.projection_run_id else None
            ),
            "decided_by": str(actor_id) if actor_id is not None else None,
            "excluded_items": excluded,
        },
    )
    result = persist_document_extraction(
        session,
        project_id=review.project_id,
        tenant_id=review.tenant_id,
        document_id=review.document_id,
        extraction=reviewed,
        embedding=project_type_embedding_context(
            session, tenant_id=review.tenant_id, project_id=review.project_id
        ),
        project_relationships=review.project_relationships,
        projection_envelope=envelope,
        evidence_locator=evidence_locator_for_document(session, document),
        allowed_entity_types=tuple(review.allowed_entity_types),
        allowed_relationship_types=tuple(review.allowed_relationship_types),
    )
    stamp_projection_run_funnel(run, result["funnel"])
    complete_projection_run(
        session,
        run,
        status=PROJECTION_RUN_STATUS_COMPLETED,
        metadata={
            "funnel": result["funnel"],
            "items_parked": result["items_parked"],
            "cleanup": cleanup,
        },
    )
    decision = EXTRACTION_REVIEW_PARTIALLY_ACCEPTED if excluded else EXTRACTION_REVIEW_ACCEPTED
    _record_decision(
        session,
        review,
        held_run=held,
        decision=decision,
        actor_id=actor_id,
        note=note,
        decision_run_id=run.id,
    )
    review.excluded = excluded
    review.result = {**result, "cleanup": cleanup, "decision_run_id": str(run.id)}
    session.add(review)
    return _resolution_contract_ids(session, review, list(result["entity_types_touched"]))


def reject_extraction_review(
    session: Session,
    review: OntologyExtractionReview,
    *,
    actor_id: uuid.UUID | None,
    note: str | None,
) -> None:
    """Record the rejection; the graph is untouched. The caller commits."""

    _record_decision(
        session,
        review,
        held_run=held_run(session, review),
        decision=EXTRACTION_REVIEW_REJECTED,
        actor_id=actor_id,
        note=note,
        decision_run_id=None,
    )


def _record_decision(
    session: Session,
    review: OntologyExtractionReview,
    *,
    held_run: OntologyProjectionRun | None,
    decision: str,
    actor_id: uuid.UUID | None,
    note: str | None,
    decision_run_id: uuid.UUID | None,
) -> None:
    review.status = decision
    review.decided_by = actor_id
    review.decided_at = utcnow()
    review.decision_note = note
    session.add(review)
    if held_run is not None:
        record_extraction_review_decision(
            session,
            held_run,
            decision=decision,
            decided_by=actor_id,
            decision_run_id=decision_run_id,
        )


def queue_resolution_runs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_ids: set[uuid.UUID],
    actor_id: uuid.UUID | None,
) -> ResolutionQueueOutcome:
    """Queue one resolution run per contract, as the resolution workbench does.

    Extraction resolves what it writes; accepted extraction is resolved by the
    resolution worker instead of inside the request. A contract that already
    has an active run is not queued twice (that run is reported). The caller
    commits, then enqueues ``queued_run_ids``."""

    from backend.models.knowledge.identity_resolution_constants import is_active_root_conflict
    from backend.modules.ontology.identity_resolution import (
        InvalidResolutionContractError,
        create_queued_resolution_run,
    )

    outcome = ResolutionQueueOutcome()
    for contract_id in sorted(contract_ids, key=str):
        try:
            with session.begin_nested():
                run = create_queued_resolution_run(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    contract_id=contract_id,
                    actor_id=actor_id,
                )
            outcome.queued_run_ids.append(run.id)
        except IntegrityError as exc:
            if not is_active_root_conflict(exc):
                raise
            outcome.already_active_contract_ids.append(contract_id)
        except InvalidResolutionContractError as exc:
            outcome.not_queued.append({"contract_id": str(contract_id), "reason": str(exc)})
    return outcome


__all__ = [
    "EXTRACTION_REVIEW_ACCEPT_TRIGGER",
    "ExtractionReviewConflictError",
    "ExtractionReviewNotFoundError",
    "ResolutionQueueOutcome",
    "accept_extraction_review",
    "evidence_locator_for_document",
    "pending_review_for_decision",
    "queue_resolution_runs",
    "reject_extraction_review",
]
