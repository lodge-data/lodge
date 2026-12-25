"""Graph revision and membership table models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin
from backend.models.knowledge.identity_resolution_constants import GRAPH_REVISION_INACTIVE


class EntityGraphRevision(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Auditable materialized entity graph revision for rollback by activation."""

    __tablename__ = "entity_graph_revisions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "revision_number",
            name="uq_entity_graph_revision_number",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_graph_revisions_project_status",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    revision_number: int = Field(sa_column=Column(Integer, nullable=False))
    status: str = Field(default=GRAPH_REVISION_INACTIVE, max_length=32)
    parent_revision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entity_graph_revisions.id", ondelete="SET NULL")),
    )
    label: Optional[str] = Field(default=None, max_length=256)
    source_kind: str = Field(default="baseline", max_length=64)
    source_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entity_resolution_runs.id", ondelete="SET NULL")),
    )
    graph_signature: Optional[str] = Field(default=None, max_length=128)
    activated_at: Optional[datetime] = Field(default=None)
    deactivated_at: Optional[datetime] = Field(default=None)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    activated_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class EntityGraphRevisionMembership(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Canonical override rows for one graph revision.

    Revisions store sparse rows for members whose canonical endpoint differs
    from the source entity. Missing rows mean "the member is its own canonical
    entity" for that revision.
    """

    __tablename__ = "entity_graph_revision_memberships"
    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            "member_entity_id",
            "project_branch_id",
            name="uq_entity_graph_revision_membership_member",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_entity_graph_revision_memberships_revision", "revision_id"),
        Index(
            "ix_entity_graph_revision_memberships_canonical",
            "revision_id",
            "canonical_entity_id",
        ),
        Index(
            "ix_entity_graph_revision_memberships_canonical_entity",
            "canonical_entity_id",
        ),
        # An entity merge finds the retired entity's memberships by member id
        # in every revision; the unique key leads with revision_id, so without
        # this the lookup walks that whole index.
        Index(
            "ix_entity_graph_revision_memberships_member_entity",
            "member_entity_id",
        ),
        Index(
            "ix_entity_graph_revision_memberships_source_decision",
            "source_decision_id",
        ),
        # Project deletes cascade by project_id; without this they scan the table.
        Index("ix_entity_graph_revision_memberships_project", "project_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    revision_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_graph_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    canonical_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    member_entity_id: uuid.UUID
    membership_status: str = Field(default="active", max_length=32)
    source_decision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    entity_snapshot: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class EntityGraphEffectiveMembership(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Materialized effective membership set for one activated revision.

    ``entity_graph_revision_memberships`` stores per-revision DELTAS, and the
    effective graph is a recursive walk over the parent chain
    (``effective_revision_membership_cte``). That walk was measured at
    0.2-0.3s per execution and runs on every hot ontology read. Activation
    already computes the full answer and discarded it; this table is that
    answer, written in the activation transaction and read by the CTE's
    fast path with the walk as automatic fallback.

    Contents are the ``include_self_overrides=True`` variant — the superset —
    so both read variants filter from one stored set.
    ``EntityGraphEffectiveMembershipCompletion`` records that activation
    persisted the complete set, including the legitimate empty set. Any direct
    write to a revision's membership deltas clears that marker and deletes its
    rows here (``invalidate_effective_memberships``), so a stale fast path is
    structurally impossible.

    Deliberately not branch-scoped, matching what it caches: the walk reads
    membership deltas through raw SQL with no ambient branch overlay, so the
    persisted set snapshots exactly the population today's unscoped readers
    compute. Callers that need branch-exact scoping pass
    ``member_entity_filter_sql`` and never touch the fast path.
    """

    __tablename__ = "entity_graph_effective_memberships"
    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            "member_entity_id",
            name="uq_entity_graph_effective_membership_member",
        ),
        Index(
            "ix_entity_graph_effective_memberships_canonical",
            "revision_id",
            "canonical_entity_id",
        ),
    )

    revision_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_graph_revisions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    canonical_entity_id: uuid.UUID
    member_entity_id: uuid.UUID
    membership_status: str = Field(default="merged", max_length=32)
    source_decision_id: Optional[uuid.UUID] = Field(default=None)


class EntityGraphEffectiveMembershipCompletion(
    UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True
):
    """Certificate that a revision's effective set is completely materialized.

    A separate row makes an empty-but-complete set distinguishable from a
    revision whose cache has never been built or was invalidated.
    """

    __tablename__ = "entity_graph_effective_membership_completions"
    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            name="uq_entity_graph_effective_membership_completion_revision",
        ),
        CheckConstraint(
            "membership_count >= 0",
            name="ck_entity_graph_effective_membership_completion_count",
        ),
    )

    revision_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_graph_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    membership_count: int = Field(default=0, ge=0, sa_column=Column(Integer, nullable=False))
