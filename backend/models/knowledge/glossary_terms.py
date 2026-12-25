"""Business glossary terms — hierarchical, optionally project-scoped.

Each row is a named concept operators curate alongside the data
(``Revenue``, ``Customer ID``, ``Active Subscriber``). The term is
linked to assets via ``asset_glossary_term`` and surfaced
on the per-asset detail pages, in workspace filters,
and in search.

Design notes:
  - ``parent_id`` self-FK makes terms hierarchical so a glossary can
    grow from broad categories down to specific definitions. Root
    terms have parent_id NULL.
  - ``project_id`` is optional. NULL means "tenant-wide": a canonical
    term usable across every project. A project_id-scoped term
    appears only for that project. The same term string can coexist
    as tenant-wide + per-project overrides (different project_id ->
    different dedup key).
  - ``status`` drives the review workflow — ``approved`` /
    ``proposed`` / ``deprecated``. Default ``approved`` so terms
    created through the admin UI are usable immediately; proposals
    come in through a separate flow when that lands.

Unique index on ``(tenant_id, project_id, parent_id, term)`` so
operators can rename safely, and the same leaf term can exist under
different parents (``Customer / ID`` vs ``Product / ID``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class GlossaryTerm(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One named concept in the business glossary."""

    __tablename__ = "glossary_terms"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "parent_id",
            "term",
            name="uq_glossary_term_scope",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_glossary_term_scope",
            "tenant_id",
            "project_id",
        ),
        Index(
            "ix_glossary_term_parent",
            "parent_id",
        ),
    )

    # Optional project scope. NULL = tenant-wide (canonical).
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    # Self-FK for the hierarchy. NULL = root term.
    parent_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("glossary_terms.id", ondelete="SET NULL"),
            nullable=True,
            index=False,
        ),
    )
    term: str = Field(max_length=256)
    definition: Optional[str] = Field(default=None, max_length=8192)
    owner_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    # ``approved`` / ``proposed`` / ``deprecated`` — kept as a string
    # so new states land without a migration.
    status: str = Field(default="approved", max_length=32)


class GlossaryTermRead(SQLModel):
    """Response payload for a single term."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: Optional[uuid.UUID]
    parent_id: Optional[uuid.UUID]
    term: str
    definition: Optional[str]
    owner_id: Optional[uuid.UUID]
    status: str
    created_at: datetime
    updated_at: datetime
