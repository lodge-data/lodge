"""Document extractions held for review before they reach the graph."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

EXTRACTION_REVIEW_PENDING = "pending"
EXTRACTION_REVIEW_ACCEPTED = "accepted"
EXTRACTION_REVIEW_PARTIALLY_ACCEPTED = "partially_accepted"
EXTRACTION_REVIEW_REJECTED = "rejected"
EXTRACTION_REVIEW_SUPERSEDED = "superseded"
EXTRACTION_REVIEW_STATUSES: tuple[str, ...] = (
    EXTRACTION_REVIEW_PENDING,
    EXTRACTION_REVIEW_ACCEPTED,
    EXTRACTION_REVIEW_PARTIALLY_ACCEPTED,
    EXTRACTION_REVIEW_REJECTED,
    EXTRACTION_REVIEW_SUPERSEDED,
)


class OntologyExtractionReview(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One document's extractor output, held until a reviewer decides.

    ``extraction`` is the complete ``DocumentExtraction`` the extractor
    returned (teacher traces live in object storage, referenced by the
    projection run). It is immutable once stored: item keys in the review API
    index into it, and acceptance persists exactly the reviewed items with the
    scope recorded here. Nothing in this row is graph state until accepted.
    """

    __tablename__ = "ontology_extraction_reviews"
    __table_args__ = (
        Index(
            "ix_ontology_extraction_reviews_status",
            "tenant_id",
            "project_id",
            "status",
            "created_at",
        ),
        Index("ix_ontology_extraction_reviews_document", "document_id", "status"),
        Index("ix_ontology_extraction_reviews_projection_run", "projection_run_id"),
        CheckConstraint(
            "status IN ('pending','accepted','partially_accepted','rejected','superseded')",
            name="ck_ontology_extraction_reviews_status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    document_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
    )
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("ontology_projection_runs.id", ondelete="SET NULL")),
    )
    status: str = Field(default=EXTRACTION_REVIEW_PENDING, max_length=32)
    extraction: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    allowed_entity_types: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    allowed_relationship_types: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    project_relationships: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default="true"),
    )
    records_count: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default="0")
    )
    relations_count: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default="0")
    )
    extractor: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    decided_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    decided_at: Optional[datetime] = Field(default=None)
    decision_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    excluded: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    result: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))


__all__ = [
    "EXTRACTION_REVIEW_ACCEPTED",
    "EXTRACTION_REVIEW_PARTIALLY_ACCEPTED",
    "EXTRACTION_REVIEW_PENDING",
    "EXTRACTION_REVIEW_REJECTED",
    "EXTRACTION_REVIEW_STATUSES",
    "EXTRACTION_REVIEW_SUPERSEDED",
    "OntologyExtractionReview",
]
