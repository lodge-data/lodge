"""Store a document's extraction as a pending review instead of writing it."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.ontology_extraction_reviews import (
    EXTRACTION_REVIEW_PENDING,
    EXTRACTION_REVIEW_SUPERSEDED,
    OntologyExtractionReview,
)
from backend.modules.ontology.foundry.records import DocumentExtraction

_DOCUMENT_REVIEW_LOCK_SQL = text(
    "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:lock_key AS text), 0))"
)


def lock_document_reviews(session: Session, document_id: uuid.UUID) -> None:
    """Serialize holding and deciding reviews of one document.

    A new hold supersedes the pending review a decision may be reading; the
    transaction-scoped lock makes one wait for the other, so a document never
    ends up with two pending reviews or a decision on a superseded one."""

    session.execute(
        _DOCUMENT_REVIEW_LOCK_SQL,
        {"lock_key": f"extraction-review:{current_project_branch_id()}:{document_id}"},
    )


def stored_extraction(extraction: DocumentExtraction) -> dict[str, Any]:
    """The extraction as stored for review: everything but the teacher traces,
    which are already persisted as the run's content-addressed artifact."""

    return extraction.model_dump(mode="json", exclude={"teacher_traces"})


def supersede_pending_reviews(
    session: Session, *, project_id: uuid.UUID, document_id: uuid.UUID
) -> int:
    """Supersede the document's pending reviews: a newer extraction replaces
    them, whether it is held too or written directly. Their held runs stop
    reading as needing review. Returns how many were superseded."""

    from backend.modules.ontology.document_entity_projection_runs import (
        record_extraction_review_decision,
    )

    pending = (
        select(OntologyExtractionReview)
        .where(col(OntologyExtractionReview.document_id) == document_id)
        .where(col(OntologyExtractionReview.project_id) == project_id)
        .where(col(OntologyExtractionReview.status) == EXTRACTION_REVIEW_PENDING)
    )
    # Every direct extraction calls this, and most projects never hold one:
    # skip the document lock unless there is something to supersede. A review
    # held after this check comes from a concurrent extraction of the same
    # document, which holds the lock itself and supersedes whatever it finds.
    if session.scalars(pending.limit(1)).first() is None:
        return 0
    lock_document_reviews(session, document_id)
    older = session.scalars(pending).all()
    for review in older:
        review.status = EXTRACTION_REVIEW_SUPERSEDED
        session.add(review)
        run = held_run(session, review)
        if run is not None:
            record_extraction_review_decision(
                session,
                run,
                decision=EXTRACTION_REVIEW_SUPERSEDED,
                decided_by=None,
                decision_run_id=None,
            )
    return len(older)


def held_run(session: Session, review: OntologyExtractionReview) -> Any | None:
    """The projection run that held ``review``, if it was held by one."""

    from backend.models.knowledge.ontology_projections import OntologyProjectionRun

    if review.projection_run_id is None:
        return None
    return session.get(OntologyProjectionRun, review.projection_run_id)


def hold_document_extraction(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    extraction: DocumentExtraction,
    projection_run_id: uuid.UUID | None,
    allowed_entity_types: tuple[str, ...],
    allowed_relationship_types: tuple[str, ...],
    project_relationships: bool,
) -> OntologyExtractionReview:
    """Persist ``extraction`` as the document's pending review.

    Writes nothing to the graph. A pending review of the same document from an
    earlier extraction is superseded: the newer read is the one to review.
    The caller commits."""

    supersede_pending_reviews(session, project_id=project_id, document_id=document_id)
    review = OntologyExtractionReview(
        tenant_id=tenant_id,
        project_branch_id=current_project_branch_id(),
        project_id=project_id,
        document_id=document_id,
        projection_run_id=projection_run_id,
        status=EXTRACTION_REVIEW_PENDING,
        extraction=stored_extraction(extraction),
        allowed_entity_types=list(allowed_entity_types),
        allowed_relationship_types=list(allowed_relationship_types),
        project_relationships=project_relationships,
        records_count=len(extraction.records),
        relations_count=len(extraction.relations),
        extractor=dict(extraction.extractor),
    )
    session.add(review)
    session.flush()
    return review


__all__ = [
    "held_run",
    "hold_document_extraction",
    "lock_document_reviews",
    "stored_extraction",
    "supersede_pending_reviews",
]
