"""Transform approval workflow.

A :class:`TransformApprovalProposal` represents a request from
a transform author to pin a specific :class:`AssetVersion` of a
transform as the project's "production" version. Workflow:

- Author proposes a version (status=pending). One pending
  proposal per transform — the partial unique index in the
  migration enforces this at the DB level so concurrent writes
  can't both land pending rows.
- A project admin (someone other than the proposer; self-approve
  is forbidden) approves or denies.
- On approve: the parent :class:`Transform` row's
  ``published_version_id`` / ``published_at`` / ``published_by``
  get stamped. The previously-published version (if any) is
  superseded — historical approved proposals stay in this table
  for audit but stop driving runtime behavior.
- On deny: the proposal stays in this table for the audit trail.
  A fresh proposal can be made after a deny since the unique
  constraint only excludes the ``status='pending'`` slice.

What's intentionally NOT modeled here:

- Run-time gating. The /run endpoint still uses the live
  ``transform.source_code``, NOT the published version. Wiring
  the executor to require ``published_version_id`` is a separate
  behavior change; this table is purely additive on its own.
- Multi-step review (multiple approvers). One approver per
  proposal — institutional research projects in this codebase's
  user base have flat-or-near-flat review hierarchies; multi-
  step review can be added if operators ask for it.
- Auto-deny stale proposals. A proposal pending for weeks stays
  pending. The list endpoint surfaces ``proposed_at`` so admins
  can age out stale entries manually.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Text, text
from sqlmodel import Field, Index, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class TransformApprovalProposal(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One propose / decide cycle for pinning a transform version
    as the project's production version."""

    __tablename__ = "transform_approval_proposals"
    __table_args__ = (
        Index(
            "ix_transform_approval_transform",
            "transform_id",
        ),
        Index(
            "ix_transform_approval_status",
            "status",
        ),
        # Partial unique index — only ONE pending proposal per
        # transform. After a decision lands the row is no longer
        # pending and the constraint releases for the next round.
        # Defined at the model level (not migration-only) so
        # ``SQLModel.metadata.create_all`` (used by the test
        # suite) builds it identically to the alembic upgrade.
        # Without this, integration tests that exercise the
        # 409-on-duplicate-pending path would silently land two
        # pending rows and the assertion would fail at runtime
        # — which is exactly the hole a migration-only-index
        # design leaves behind.
        Index(
            "uq_transform_approval_one_pending",
            "transform_id",
            "project_branch_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied')",
            name="ck_transform_approval_status",
        ),
    )

    transform_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("transforms.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="projects.id",
        index=True,
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    # ON DELETE SET NULL — preserve the proposal row for audit
    # even if the version is deleted later. ``version_number``
    # below is the human-readable denormalization that survives
    # the FK going to NULL.
    version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    version_number: int = Field(sa_column=Column(Integer, nullable=False))
    status: str = Field(default="pending", max_length=16)
    proposed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # ``timezone=True`` mirrors the migration so SQLModel's
    # create_all (used by the test suite) produces an identical
    # column shape to alembic upgrade. Without it, naive
    # datetimes round-trip and tz-aware comparisons against
    # ``utcnow()`` break silently — the same trap the
    # ``last_run_at`` column already documents.
    proposed_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    reason: Optional[str] = Field(default=None, sa_column=Column(Text))
    decided_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    decided_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    decision_note: Optional[str] = Field(default=None, sa_column=Column(Text))


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class TransformApprovalProposalRead(SQLModel):
    """Wire-shape for proposal responses. Includes everything
    operators need to render a per-proposal row in the admin UI:
    who proposed, when, against which version, status, and
    decision metadata if decided."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: Optional[uuid.UUID]
    project_branch_id: Optional[uuid.UUID]
    transform_id: uuid.UUID
    version_id: Optional[uuid.UUID]
    version_number: int
    status: str
    proposed_by: Optional[uuid.UUID]
    proposed_at: datetime
    reason: Optional[str]
    decided_by: Optional[uuid.UUID]
    decided_at: Optional[datetime]
    decision_note: Optional[str]
    created_at: datetime
    updated_at: datetime


class TransformApprovalProposalCreate(SQLModel):
    """POST body. ``version_id`` must reference an
    :class:`AssetVersion` belonging to this transform; the API
    rejects cross-asset version-swaps with 422 before any state
    mutation."""

    version_id: uuid.UUID
    reason: Optional[str] = Field(default=None, max_length=4096)


class TransformApprovalDecisionBody(SQLModel):
    """Approve / deny request body. Decision note is optional;
    if absent we stamp NULL in ``decision_note`` rather than the
    empty string so the column stays meaningful."""

    note: Optional[str] = Field(default=None, max_length=4096)


__all__ = [
    "TransformApprovalDecisionBody",
    "TransformApprovalProposal",
    "TransformApprovalProposalCreate",
    "TransformApprovalProposalRead",
]
