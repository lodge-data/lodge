"""Polymorphic link between an asset and a glossary term.

One row = one term assigned to one asset. Same asset can carry any
number of terms; same term can be assigned to any number of
assets. Duplicates suppressed via the unique constraint so repeated
``attach_term`` calls are idempotent.

``ON DELETE CASCADE`` on the term FK — deleting a term wipes its
assignments. Without cascade, deleted terms would leave dangling
``term_id`` pointers that the per-asset view would have to filter
manually. Dedup table, not audit history — we don't need to
preserve past assignments (the audit log still records the verb if
callers route through ``publish_and_persist``).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class AssetGlossaryTerm(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One (asset, term) assignment."""

    __tablename__ = "asset_glossary_terms"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "asset_id",
            "term_id",
            "project_branch_id",
            name="uq_asset_term",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_asset_term_asset",
            "tenant_id",
            "asset_kind",
            "asset_id",
        ),
        Index(
            "ix_asset_term_term",
            "term_id",
        ),
    )

    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    term_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("glossary_terms.id", ondelete="CASCADE"),
            nullable=False,
            index=False,
        ),
    )


class AssetGlossaryTermRead(SQLModel):
    """Response payload."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    term_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
