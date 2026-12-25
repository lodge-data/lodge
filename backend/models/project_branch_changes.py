"""The project-branch change ledger: one row per branch-local working-tree change.

A change's staged state is derived, not stored per row: see
``backend.modules.project_branches.stage_state``, the only reader of the
staging columns below.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

#: A ledger row for a copy-on-write working copy (its id differs from Main's).
WORKING_COPY_SQL = "resource_id <> logical_resource_id"

#: Drawn by every write to a change row. Stage all records the value it draws
#: as the branch's watermark, so a later write unstages a row by raising it.
PROJECT_BRANCH_CHANGE_SEQ = Sequence("project_branch_change_seq", metadata=SQLModel.metadata)


class ProjectBranchChange(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """One branch-local working-tree change and its staging overrides."""

    __tablename__ = "project_branch_changes"
    __table_args__ = (
        UniqueConstraint(
            "branch_id",
            "resource_kind",
            "resource_id",
            name="uq_project_branch_change_resource",
        ),
        CheckConstraint(
            "change_type IN ('created','updated','deleted')",
            name="ck_project_branch_change_type",
        ),
        Index(
            "ix_project_branch_changes_environment",
            "branch_id",
            "updated_at",
        ),
        Index(
            "ix_project_branch_changes_project",
            "tenant_id",
            "project_id",
            "updated_at",
            postgresql_include=["branch_id", "resource_kind"],
        ),
        # The ledger is read as a sorted, filtered page on every agent branch
        # call and review page. Column order matches the listing's ORDER BY,
        # so the sort is index-served instead of re-sorting the branch.
        Index(
            "ix_project_branch_changes_listing",
            "branch_id",
            "resource_kind",
            "display_name",
            "id",
        ),
        Index(
            "ix_project_branch_changes_overlay_lookup",
            "branch_id",
            "resource_kind",
            "logical_resource_id",
            postgresql_include=["project_id", "tenant_id", "resource_id"],
        ),
        Index(
            "ix_project_branch_changes_resource_id",
            "resource_id",
            postgresql_include=[
                "branch_id",
                "project_id",
                "tenant_id",
                "resource_kind",
                "logical_resource_id",
            ],
        ),
        # Explicitly staged rows (selective ``git add``). Stage all does not
        # write here, so this holds only what was staged one change at a time.
        Index(
            "ix_project_branch_changes_staged",
            "branch_id",
            "id",
            postgresql_where=text("staged IS TRUE"),
        ),
        # Readiness finds the few unsettled changes of a branch whose ledger
        # is mostly committed (summarize_unsettled_archived_entity_overlays);
        # a commit under a stage-all watermark seeks its rows here.
        Index(
            "ix_project_branch_changes_unsettled",
            "branch_id",
            "resource_kind",
            "resource_id",
            postgresql_where=text(
                "committed_fingerprint IS NULL "
                "OR after_fingerprint IS DISTINCT FROM committed_fingerprint"
            ),
        ),
        # Commit batches seek explicitly staged rows in resource-key order.
        Index(
            "ix_project_branch_changes_staged_resource",
            "branch_id",
            "resource_kind",
            "resource_id",
            postgresql_where=text("staged IS TRUE"),
        ),
        # Live ledger rows per kind, counted from the index by the layered
        # merge's ledger parity check.
        Index(
            "ix_project_branch_changes_live",
            "branch_id",
            "resource_kind",
            postgresql_where=text("change_type <> 'deleted'"),
        ),
        # Copy-on-write working copies of a branch, whatever their status: the
        # layered merge remaps and evicts them without reading the whole ledger.
        Index(
            "ix_project_branch_changes_working_copies",
            "branch_id",
            "resource_kind",
            "resource_id",
            postgresql_include=["logical_resource_id", "change_type"],
            postgresql_where=text(WORKING_COPY_SQL),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    resource_kind: str = Field(max_length=64)
    resource_id: uuid.UUID = Field()
    logical_resource_id: uuid.UUID = Field(index=True)
    display_name: str = Field(max_length=512)
    change_type: str = Field(default="created", max_length=32)
    # Explicitly staged. Not the staged state: read it through ``stage_state``.
    staged: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    # The branch stage epoch in which this row was explicitly unstaged; it
    # keeps a standing stage all from covering the row until the next one.
    stage_epoch: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    # Drawn from ``project_branch_change_seq`` by every write; NULL (read as 0)
    # on rows written before the sequence existed.
    change_seq: Optional[int] = Field(
        default=None,
        sa_column=Column(
            BigInteger, nullable=True, server_default=text("nextval('project_branch_change_seq')")
        ),
    )
    summary: Optional[str] = Field(default=None, sa_column=Column(Text))
    before_fingerprint: Optional[str] = Field(default=None, max_length=64)
    after_fingerprint: Optional[str] = Field(default=None, max_length=64)
    staged_fingerprint: Optional[str] = Field(default=None, max_length=64)
    committed_fingerprint: Optional[str] = Field(default=None, max_length=64)
    staged_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    staged_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    details: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["PROJECT_BRANCH_CHANGE_SEQ", "ProjectBranchChange", "WORKING_COPY_SQL"]
