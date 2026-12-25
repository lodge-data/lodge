"""Durable project-branch working tree, commits, and merge execution."""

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
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime.contract import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import (
    ArchiveMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
    utcnow,
)
from backend.models.project_branch_changes import (
    PROJECT_BRANCH_CHANGE_SEQ,
    WORKING_COPY_SQL,
    ProjectBranchChange,
)

#: A commit entry a merge applies per change: a copy-on-write edit, a deletion,
#: or any non-graph resource. Branch-created entities and relationships are not.
PER_CHANGE_ENTRY_SQL = (
    "(resource_id <> logical_resource_id OR change_type = 'deleted' "
    "OR resource_kind NOT IN ('entity', 'relationship'))"
)


class ProjectBranch(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """An isolated project working tree based on Main."""

    __tablename__ = "project_branches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','merging','merged','deleting','deleted','archived')",
            name="ck_project_branch_status",
        ),
        Index(
            "uq_project_branch_project_name_active",
            "project_id",
            "name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_project_branches_project", "tenant_id", "project_id", "created_at"),
        CheckConstraint(
            "purpose IN ('user','merge_residual')",
            name="ck_project_branch_purpose",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    status: str = Field(default="active", max_length=32)
    # ``merge_residual`` branches hold rows a merge did not promote;
    # they are hidden from the branch catalog.
    purpose: str = Field(
        default="user",
        sa_column=Column(Text, nullable=False, server_default="user"),
    )
    created_from_snapshot_id: Optional[uuid.UUID] = Field(default=None, index=True)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    proposed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    proposed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    merged_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    merged_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    # When every foreign target this branch wrote became registered
    # (``project_branch_foreign_targets``): at creation for a branch the
    # registry triggers see from its first write, after the backfill for one
    # that wrote before them. A layered merge refuses to rely on the registry
    # before this is set.
    foreign_targets_registered_at: Optional[datetime] = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=True, server_default=text("now()")),
    )
    # Branch-wide staging (``modules/project_branches/stage_state``): stage
    # all records a change-sequence watermark instead of flipping every row,
    # and unstage all, stage all and commit each start a new epoch.
    stage_epoch: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default="0")
    )
    stage_watermark: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    stage_all_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # The branch's own identity-resolution head. Resolution inside a branch
    # activates branch-labelled revisions, and Main's pointer
    # (``projects.active_entity_graph_revision_id``) must never name one:
    # Main cannot see a branch revision, so it would resolve to nothing. NULL
    # means the branch has not activated a revision and reads Main's. A merge
    # promotes the chain to Main when it descends from Main's active revision
    # (``merge_graph_revisions``).
    active_entity_graph_revision_id: Optional[uuid.UUID] = Field(default=None)


class ProjectBranchCommit(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """A link in a branch's ``seq`` chain: format 1 snapshot, 2 delta (see commit_tree)."""

    __tablename__ = "project_branch_commits"
    __table_args__ = (
        Index(
            "ix_project_branch_commits_environment",
            "branch_id",
            "created_at",
        ),
        UniqueConstraint("branch_id", "seq", name="uq_project_branch_commits_seq"),
        CheckConstraint("format IN (1, 2)", name="ck_project_branch_commits_format"),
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
    parent_commit_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branch_commits.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    message: str = Field(max_length=512)
    tree_fingerprint: str = Field(max_length=64, index=True)
    seq: int
    format: int = Field(default=1, sa_type=SmallInteger, sa_column_kwargs={"server_default": "1"})
    entry_count: Optional[int] = Field(default=None, sa_type=BigInteger)
    base_commit_id: Optional[uuid.UUID] = None
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


class ProjectBranchCommitEntry(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """A frozen resource fingerprint; a delta row lives from commit_seq to superseded_seq."""

    __tablename__ = "project_branch_commit_entries"
    __table_args__ = (
        UniqueConstraint(
            "commit_id",
            "resource_kind",
            "resource_id",
            name="uq_project_branch_commit_entry_resource",
        ),
        Index(
            "ix_project_branch_commit_entries_commit",
            "commit_id",
            "resource_kind",
        ),
        Index(
            "uq_project_branch_commit_entries_delta",
            *("branch_id", "resource_kind", "resource_id", "commit_seq"),
            unique=True,
            postgresql_where=text("commit_seq IS NOT NULL"),
        ),
        # Entries a layered merge writes for (``commit_tree.tree_select`` with
        # ``per_change_only``): everything except branch-created graph rows,
        # which become Main by membership. Snapshot and delta inputs each.
        Index(
            "ix_project_branch_commit_entries_per_change",
            "commit_id",
            "resource_kind",
            "resource_id",
            postgresql_where=text(PER_CHANGE_ENTRY_SQL),
        ),
        # Entries a range of delta commits retired, for stored readiness.
        Index(
            "ix_project_branch_commit_entries_superseded",
            "branch_id",
            "superseded_seq",
            postgresql_where=text("superseded_seq IS NOT NULL"),
        ),
        Index(
            "ix_project_branch_commit_entries_delta_per_change",
            *("branch_id", "commit_seq", "resource_kind", "resource_id"),
            postgresql_where=text(f"commit_seq IS NOT NULL AND {PER_CHANGE_ENTRY_SQL}"),
        ),
    )

    commit_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_branch_commits.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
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
    resource_id: uuid.UUID = Field(index=True)
    logical_resource_id: uuid.UUID = Field(index=True)
    display_name: str = Field(max_length=512)
    change_type: str = Field(max_length=32)
    fingerprint: str = Field(max_length=64)
    details: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    commit_seq: Optional[int] = None
    superseded_seq: Optional[int] = None


#: How a branch run's own status literals map onto the shared run lifecycle.
#:
#: ``stalled`` is the one new literal: a run whose worker is alive and whose
#: lease is fresh, but whose work has stopped moving. It is not terminal and
#: does not stop the worker; it exists so that "purging asset materializations
#: 12 of 57" for twenty-five minutes reads as broken instead of busy.
#:
#: ``cancelling`` is gone as a *status*. It said nothing that
#: ``cancel_requested`` did not already say, and it cost the run its place in
#: the lifecycle: a status outside the claimed set cannot heartbeat, cannot
#: report progress and cannot be reclaimed, so a branch whose cancellation
#: stalled was locked for good. Cancellation is now a flag on a run that stays
#: ``running``, and the operator-facing word lives in ``stage``.
BRANCH_RUN_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("succeeded", "failed", "cancelled"),
    # Accepted while workers from before the lifecycle migration drain. Those
    # workers still persist cancellation as a status instead of a flag/stage.
    claimed_aliases=("cancelling",),
)


class ProjectBranchMergeRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    RunLeaseMixin,
    SQLModel,
    table=True,
):
    """Durable merge or delete execution with progress and cancellation."""

    __tablename__ = "project_branch_merge_runs"
    __table_args__ = (
        CheckConstraint(
            "action IN ('merge','delete','stage','unstage','commit','revert','rebase',"
            "'recover_leftovers')",
            name="ck_project_branch_merge_run_action",
        ),
        CheckConstraint(
            "status IN "
            "('queued','running','stalled','cancelling','cancelled','succeeded','failed')",
            name="ck_project_branch_merge_run_status",
        ),
        Index(
            "ix_project_branch_merge_runs_environment",
            "branch_id",
            "created_at",
        ),
        # Replaces a full index on (status, lease_expires_at): the recovery
        # sweep only ever looks at active runs, and every terminal run a
        # project has ever finished sat in that index forever.
        run_lease_activity_index("project_branch_merge_runs", BRANCH_RUN_STATUSES),
        run_dispatch_activity_index("project_branch_merge_runs", BRANCH_RUN_STATUSES),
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
    action: str = Field(max_length=32)
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", max_length=64)
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    report: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    cancel_requested: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    started_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    completed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


__all__ = [
    "BRANCH_RUN_STATUSES",
    "PROJECT_BRANCH_CHANGE_SEQ",
    "WORKING_COPY_SQL",
    "ProjectBranchChange",
    "ProjectBranchCommit",
    "ProjectBranchCommitEntry",
    "ProjectBranchMergeRun",
]
