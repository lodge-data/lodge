"""Directed relationships between glossary terms.

Each row = ``(term_id, related_term_id, relationship_type)``.
Relationship types:
  - ``synonym`` — symmetric (create both directions explicitly so
    the service layer's idempotent-upsert handles both sides).
  - ``related`` — symmetric. Same write-both-ways contract as
    ``synonym`` for consistency; the distinction is semantic only.
  - ``broader`` / ``narrower`` — directed and inverse. Writing
    ``A broader B`` implies ``B narrower A``; the service layer
    emits both rows on a single call so the reverse lookup works.

We store every direction explicitly instead of relying on a query-
side OR because:
  1. The ``related_term_id`` index covers the reverse lookup for
     free — no second join.
  2. Operators may want to delete one side but keep the other
     (demoting a bidirectional link to directional).

``ON DELETE CASCADE`` on both term FKs so dropping a term wipes
its relationships.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Column, ForeignKey
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class TermRelationship(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One directed term relationship."""

    __tablename__ = "term_relationships"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "term_id",
            "related_term_id",
            "relationship_type",
            "project_branch_id",
            name="uq_term_relationship",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_term_relationship_forward",
            "tenant_id",
            "term_id",
        ),
        Index(
            "ix_term_relationship_reverse",
            "tenant_id",
            "related_term_id",
        ),
        # Self-loops would make the reverse-lookup logic ambiguous
        # (same id on both sides).
        CheckConstraint(
            "term_id <> related_term_id",
            name="ck_term_relationship_no_self",
        ),
    )

    term_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("glossary_terms.id", ondelete="CASCADE"),
            nullable=False,
            index=False,
        ),
    )
    related_term_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("glossary_terms.id", ondelete="CASCADE"),
            nullable=False,
            index=False,
        ),
    )
    relationship_type: str = Field(max_length=32)


class TermRelationshipRead(SQLModel):
    """Response payload."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    term_id: uuid.UUID
    related_term_id: uuid.UUID
    relationship_type: str
    created_at: datetime
    updated_at: datetime
