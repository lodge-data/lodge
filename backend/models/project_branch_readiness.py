"""Stored merge readiness of a branch commit, and the log that keeps it current.

``project_branch_readiness`` holds, per branch, the last commit whose
readiness verdict passed, the watermark it was checked at, and its conflicts
(all auto-skippable, since the verdict passed). The next check of a later
commit re-evaluates only the entries its commit delta, the branch worktree or
Main touched since that watermark (``modules/project_branches/readiness_store``).

``project_branch_readiness_log`` is written by statement-level triggers
(``backend.migrations.readiness_log_triggers``) with the ids each statement
changed in the tables graph readiness reads, per project. A reader takes every
row written after its watermark: rows with a higher ``seq``, and rows with a
lower one whose transaction the watermark's snapshot could not see.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Identity, Index, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlmodel import Field, SQLModel

from backend.models.base import utcnow


class ProjectBranchReadiness(SQLModel, table=True):
    """The last passing readiness verdict of one branch."""

    __tablename__ = "project_branch_readiness"

    branch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"), primary_key=True, nullable=False
        )
    )
    commit_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("project_branch_commits.id", ondelete="CASCADE"), nullable=False
        )
    )
    # The log position and the snapshot the verdict was read at, and the
    # transaction that read it (its own earlier writes were visible to it).
    log_seq: int = Field(sa_column=Column(BigInteger, nullable=False))
    snapshot: str = Field(sa_column=Column(Text, nullable=False))
    own_xid: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    # Every conflict of the verdict, as ``BranchConflict.as_row`` plus ``check``.
    conflicts: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]")
    )
    verified_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


class ProjectBranchReadinessLog(SQLModel, table=True):
    """Ids one statement changed in a table graph readiness reads."""

    __tablename__ = "project_branch_readiness_log"
    __table_args__ = (
        Index("ix_project_branch_readiness_log_project", "project_id", "seq"),
        Index("ix_project_branch_readiness_log_xact", "project_id", "xact_id"),
        Index("ix_project_branch_readiness_log_created", "created_at"),
    )

    seq: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, Identity(always=False), primary_key=True)
    )
    xact_id: int = Field(
        sa_column=Column(
            BigInteger, nullable=False, server_default=text("(pg_current_xact_id()::text)::bigint")
        )
    )
    project_id: uuid.UUID = Field(sa_column=Column(UUID(as_uuid=True), nullable=False))
    table_name: str = Field(sa_column=Column(Text, nullable=False))
    ids: list[uuid.UUID] = Field(sa_column=Column(ARRAY(UUID(as_uuid=True)), nullable=False))
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    )


__all__ = ["ProjectBranchReadiness", "ProjectBranchReadinessLog"]
