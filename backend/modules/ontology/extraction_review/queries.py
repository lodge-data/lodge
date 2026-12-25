"""Read models for the extraction review queue."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.knowledge.ontology_extraction_reviews import (
    EXTRACTION_REVIEW_PENDING,
    OntologyExtractionReview,
)
from backend.modules.ontology.foundry.records import DocumentExtraction

#: Columns the queue reads; the stored extraction is only loaded for detail.
_SUMMARY_COLUMNS = (
    col(OntologyExtractionReview.id),
    col(OntologyExtractionReview.project_id),
    col(OntologyExtractionReview.document_id),
    col(OntologyExtractionReview.projection_run_id),
    col(OntologyExtractionReview.status),
    col(OntologyExtractionReview.records_count),
    col(OntologyExtractionReview.relations_count),
    col(OntologyExtractionReview.extractor),
    col(OntologyExtractionReview.excluded),
    col(OntologyExtractionReview.decided_by),
    col(OntologyExtractionReview.decided_at),
    col(OntologyExtractionReview.decision_note),
    col(OntologyExtractionReview.created_at),
)


@dataclass(frozen=True)
class ReviewPage:
    items: list[dict[str, Any]]
    total: int


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _summary(row: Any, document_title: str | None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "document_id": str(row.document_id),
        "document_name": document_title or "",
        "projection_run_id": str(row.projection_run_id) if row.projection_run_id else None,
        "status": row.status,
        "records_count": row.records_count,
        "relations_count": row.relations_count,
        "excluded_count": len(row.excluded or []),
        "extractor": {
            "model": str((row.extractor or {}).get("model", "")),
            "prompt_version": str((row.extractor or {}).get("prompt_version", "")),
        },
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "decided_at": _iso(row.decided_at),
        "decision_note": row.decision_note,
        "extracted_at": _iso(row.created_at),
    }


def _project_filter(stmt: Any, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID) -> Any:
    stmt = stmt.where(col(OntologyExtractionReview.project_id) == project_id)
    if tenant_id is None:
        return stmt.where(col(OntologyExtractionReview.tenant_id).is_(None))
    return stmt.where(col(OntologyExtractionReview.tenant_id) == tenant_id)


def list_extraction_reviews(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    status: str | None,
    limit: int,
    offset: int,
) -> ReviewPage:
    """One page of the project's reviews, newest extraction first."""

    rows_stmt = sa.select(*_SUMMARY_COLUMNS, col(Document.title)).join(
        Document, col(Document.id) == col(OntologyExtractionReview.document_id)
    )
    count_stmt = select(sa.func.count()).select_from(OntologyExtractionReview)
    rows_stmt = _project_filter(rows_stmt, tenant_id=tenant_id, project_id=project_id)
    count_stmt = _project_filter(count_stmt, tenant_id=tenant_id, project_id=project_id)
    if status is not None:
        rows_stmt = rows_stmt.where(col(OntologyExtractionReview.status) == status)
        count_stmt = count_stmt.where(col(OntologyExtractionReview.status) == status)
    rows_stmt = (
        rows_stmt.order_by(
            col(OntologyExtractionReview.created_at).desc(),
            col(OntologyExtractionReview.id).desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    rows = session.execute(rows_stmt).all()
    return ReviewPage(
        items=[_summary(row, row.title) for row in rows],
        total=int(session.execute(count_stmt).scalar_one()),
    )


def review_summary(session: Session, review: OntologyExtractionReview) -> dict[str, Any]:
    """The queue row of one review, with its decision outcome when decided."""

    document = session.get(Document, review.document_id)
    return {
        **_summary(review, document.title if document is not None else None),
        "outcome": _outcome(review),
    }


def _outcome(review: OntologyExtractionReview) -> dict[str, Any] | None:
    if review.result is None:
        return None
    result = review.result
    return {
        "entities_created": int(result.get("created", 0)),
        "entities_merged": int(result.get("merged", 0)),
        "relationships_created": int(result.get("relationships", 0)),
        "decision_run_id": result.get("decision_run_id"),
        "resolution": result.get("resolution"),
    }


def count_pending_extraction_reviews(
    session: Session, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID
) -> int:
    stmt = select(sa.func.count()).select_from(OntologyExtractionReview)
    stmt = _project_filter(stmt, tenant_id=tenant_id, project_id=project_id)
    stmt = stmt.where(col(OntologyExtractionReview.status) == EXTRACTION_REVIEW_PENDING)
    return int(session.execute(stmt).scalar_one())


def extraction_review_detail(session: Session, review: OntologyExtractionReview) -> dict[str, Any]:
    """The review with its items grouped for reading, evidence cited by page."""

    from backend.modules.ontology.extraction_review.decisions import (
        evidence_locator_for_document,
    )
    from backend.modules.ontology.extraction_review.items import review_items

    document = session.get(Document, review.document_id)
    locator = evidence_locator_for_document(session, document) if document is not None else None
    extraction = DocumentExtraction.model_validate(review.extraction)
    return {
        **_summary(review, document.title if document is not None else None),
        "excluded": list(review.excluded or []),
        "scope": {
            "allowed_entity_types": list(review.allowed_entity_types),
            "allowed_relationship_types": list(review.allowed_relationship_types),
            "project_relationships": review.project_relationships,
        },
        "outcome": _outcome(review),
        **review_items(extraction, locator),
    }


__all__ = [
    "ReviewPage",
    "count_pending_extraction_reviews",
    "extraction_review_detail",
    "list_extraction_reviews",
    "review_summary",
]
