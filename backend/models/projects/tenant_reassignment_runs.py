"""Durable worker runs for moving one project to a different tenant.

A move re-stamps ``tenant_id`` on every row the project owns, across every
project-scoped and entity-child table in the schema. That is bounded by the
size of the database rather than by the size of the project, so it can, and
does, outlive an HTTP request: this table is what makes the move observable,
cancellable and recoverable while it runs.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import model_validator
from sqlalchemy import Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime.contract import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.core.runtime.health import RunHealth, run_health
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

TENANT_REASSIGNMENT_RUN_TABLE = "project_tenant_reassignment_runs"

#: ``stalled`` is not terminal: a move that has stopped reporting becomes
#: visible as stalled and returns to ``running`` on its next progress write.
#: Ending slow work is the deadline's job, not the stall detector's.
TENANT_REASSIGNMENT_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "cancelled"),
)


class ProjectTenantReassignmentRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    RunLeaseMixin,
    SQLModel,
    table=True,
):
    """Append-only audit and control row for one project tenant move."""

    __tablename__ = TENANT_REASSIGNMENT_RUN_TABLE
    __table_args__ = (
        Index("ix_project_tenant_move_project", "project_id", "created_at"),
        run_lease_activity_index(TENANT_REASSIGNMENT_RUN_TABLE, TENANT_REASSIGNMENT_STATUSES),
        run_dispatch_activity_index(TENANT_REASSIGNMENT_RUN_TABLE, TENANT_REASSIGNMENT_STATUSES),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_name: str = Field(max_length=256)
    #: Where the project was when the move was requested. Kept as a plain
    #: column, not a foreign key, so the audit row survives a later tenant
    #: deletion, and NULL where the project had no tenant at all.
    source_tenant_id: Optional[uuid.UUID] = Field(default=None)
    target_tenant_id: uuid.UUID
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )
    status: str = Field(default="queued", max_length=32)
    #: The table currently being re-stamped, or a lifecycle label. This is what
    #: an operator reads while a move grinds through a 19 GB table.
    stage: str = Field(default="queued", max_length=128)
    #: Rows re-stamped per table, for the tables that had any.
    counts: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)
    cancel_requested_at: Optional[datetime] = Field(default=None)
    cancel_requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )


class ProjectTenantReassignmentRunRead(SQLModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    project_name: str
    source_tenant_id: Optional[uuid.UUID]
    target_tenant_id: uuid.UUID
    requested_by: Optional[uuid.UUID]
    status: str
    stage: str
    counts: dict
    error: Optional[str]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    cancel_requested_at: Optional[datetime]
    cancel_requested_by: Optional[uuid.UUID]
    lease_expires_at: Optional[datetime]
    heartbeat_at: Optional[datetime] = None
    progress_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    first_claimed_at: Optional[datetime] = None
    attempt_count: int = 0
    work_units_done: int = 0
    work_units_total: Optional[int] = None
    failure_kind: Optional[str] = None
    blocked_reason: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    #: Phase, stalled, seconds since progress, time to deadline: computed once
    #: here so every reader of a move agrees on whether it is still moving.
    health: Optional[RunHealth] = None

    @model_validator(mode="after")
    def _attach_health(self) -> "ProjectTenantReassignmentRunRead":
        # Imported here because the run kind's dispatch function reaches the
        # worker module, and the worker imports this model.
        from backend.modules.projects.tenant_reassignment_run_kind import (
            TENANT_REASSIGNMENT_RUN_KIND,
        )

        object.__setattr__(self, "health", run_health(TENANT_REASSIGNMENT_RUN_KIND, self))
        return self


__all__ = [
    "TENANT_REASSIGNMENT_RUN_TABLE",
    "TENANT_REASSIGNMENT_STATUSES",
    "ProjectTenantReassignmentRun",
    "ProjectTenantReassignmentRunRead",
]
