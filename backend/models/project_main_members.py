"""Branches whose rows count as Main (merge by membership).

A merged branch joins Main by one ``ProjectMainMember`` row instead of every
promoted row being relabelled to ``project_branch_id IS NULL``. Compaction
later relabels the member's rows in the background and marks it ``compacted``.
A member is Main in every layered table; see
``core/ontology/branch_visibility.py`` and docs/project-branch-layered-main.md.

These tables must never need DDL on a live system. Every statement that reads a
layered table also reads ``project_main_members`` (the membership sub-select),
and a table lock lasts until the reading transaction commits, so long
materialization transactions hold it for minutes at a time. An ``ALTER TABLE``
here cannot acquire its ACCESS EXCLUSIVE lock (migration 0601 stalled every
deploy on exactly that). Add a new table instead.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Text,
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
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ProjectMainMember(TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "project_main_members"
    __table_args__ = (
        CheckConstraint("state IN ('member','compacted')", name="ck_project_main_member_state"),
        Index(
            "ix_project_main_members_active",
            "branch_id",
            postgresql_where=text("state = 'member'"),
        ),
    )

    # NO ACTION rather than CASCADE: a member's rows are Main's rows, so the
    # branch record must not be hard-deleted while this row names it. Unlike
    # RESTRICT, NO ACTION still lets a project delete cascade through both.
    branch_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("project_branches.id"), primary_key=True, nullable=False)
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    merge_run_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("project_branch_merge_runs.id"), nullable=False)
    )
    commit_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("project_branch_commits.id"), nullable=False)
    )
    # Hidden branch holding the rows that were not promoted.
    residual_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("project_branches.id"), nullable=True),
    )
    state: str = Field(default="member", max_length=16)
    joined_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    compacted_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class ProjectMainMemberLayer(TimestampMixin, TenantMixin, SQLModel, table=True):
    """Written with every member; the adoption triggers of migration 0602 read it.

    The retired membership merge wrote members without one, Main only in the
    merge-in-place tables. Every merge writes it now and application code
    treats every member as Main in every layered table. A separate table
    rather than a column: see the module docstring.
    """

    __tablename__ = "project_main_member_layers"

    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_main_members.branch_id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )


class ProjectMainCompactionCursor(TimestampMixin, TenantMixin, SQLModel, table=True):
    """Resumable heap-block cursor for relabelling one member's rows in one table."""

    __tablename__ = "project_main_compaction_cursors"

    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_main_members.branch_id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    table_name: str = Field(primary_key=True, max_length=128)
    next_block: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default="0")
    )
    rows_relabelled: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default="0")
    )
    finished_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: The heap pass reached the end of the table; what remains are rows it
    #: skipped (locked by a writer) or that a Main update moved behind the
    #: cursor, found through the label index.
    revisiting: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("false")),
    )


COMPACTION_RUN_TABLE = "project_main_compaction_runs"

#: ``paused`` is terminal: a relabel hit a unique key (invariant I2), so the
#: member waits for an operator instead of being retried on the next tick.
COMPACTION_RUN_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "cancelled", "paused"),
)


class ProjectMainCompactionRun(
    UUIDMixin, TimestampMixin, TenantMixin, RunLeaseMixin, SQLModel, table=True
):
    """One background pass folding a member's rows into base.

    A run is a bounded slice of the work (``max_duration``); the cursors carry
    the position, so the next run resumes where this one stopped.
    """

    __tablename__ = COMPACTION_RUN_TABLE
    __table_args__ = (
        Index("ix_project_main_compaction_runs_branch", "branch_id", "created_at"),
        run_lease_activity_index(COMPACTION_RUN_TABLE, COMPACTION_RUN_STATUSES),
        run_dispatch_activity_index(COMPACTION_RUN_TABLE, COMPACTION_RUN_STATUSES),
    )

    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_main_members.branch_id", ondelete="CASCADE"), nullable=False
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", max_length=128)
    #: ``work_units_done`` as of this run's first progress write: cumulative
    #: for the member (seeded from the per-table cursors), not this run's own
    #: contribution. Set once, by the first publish of the run's first live
    #: attempt (``COALESCE`` in ``execute_compaction_run``), so a reclaimed
    #: run's later attempts do not lose credit for its earlier ones. NULL
    #: until then, which reads as "no progress yet" rather than as zero
    #: carried-over rows. Read generically by
    #: ``deadline_breach_outcome`` through
    #: ``COMPACTION_RUN_KIND.progress_baseline_field``.
    work_units_done_at_start: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    #: Rows relabelled and remaining per table, rate, ETA and stage timings.
    progress: dict = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)
    cancel_requested_at: Optional[datetime] = Field(default=None)


__all__ = [
    "ProjectMainMemberLayer",
    "COMPACTION_RUN_STATUSES",
    "COMPACTION_RUN_TABLE",
    "ProjectMainCompactionCursor",
    "ProjectMainCompactionRun",
    "ProjectMainMember",
]
