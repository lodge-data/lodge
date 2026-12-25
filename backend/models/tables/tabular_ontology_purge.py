"""Durable worker runs for purging one retired tabular ontology mapping."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import model_validator
from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, String, Text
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

PURGE_RUN_TABLE = "tabular_ontology_mapping_purge_runs"

#: This subsystem's own status literals, mapped onto the shared phases.
#:
#: ``stalled`` is the one literal adoption adds. It is not terminal and does
#: not stop the worker: a purge that is merely silent becomes visible, and a
#: purge that resumes reporting returns to ``running`` on its next progress
#: write. Killing slow work is the deadline's job.
#:
#: Every active-set predicate in this subsystem is built from
#: ``MAPPING_PURGE_STATUSES.active`` rather than from a hand-written literal
#: list, because the hand-written list is exactly what gets forgotten when a
#: literal is added.
MAPPING_PURGE_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "cancelled"),
)


#: What a purge removes. ``all`` is every output the mapping alone supports.
#: ``links`` is only the relationships it alone supports: entities, their
#: contributions, provenance, resolution decisions and merge history stay.
MAPPING_PURGE_SCOPES: tuple[str, ...] = ("all", "links")


class TabularOntologyMappingPurgeRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    RunLeaseMixin,
    SQLModel,
    table=True,
):
    """Append-only audit and control row for a mapping-output purge."""

    __tablename__ = PURGE_RUN_TABLE
    __table_args__ = (
        Index("ix_tabular_mapping_purge_project", "project_id", "created_at"),
        Index("ix_tabular_mapping_purge_mapping", "mapping_id", "created_at"),
        # Kept for the status-only reads (branch checks, the mapping list).
        # The lease sweep uses the partial index below instead, which stays
        # small because the active set is small.
        Index("ix_tabular_mapping_purge_status", "status", "lease_expires_at"),
        run_lease_activity_index(PURGE_RUN_TABLE, MAPPING_PURGE_STATUSES),
        run_dispatch_activity_index(PURGE_RUN_TABLE, MAPPING_PURGE_STATUSES),
        CheckConstraint(
            "scope IN ('all', 'links')",
            name="ck_tabular_mapping_purge_scope",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    # Deliberately not a foreign key: the run remains auditable even if a future
    # retention policy removes the purged mapping definition.
    mapping_id: uuid.UUID
    datatable_id: uuid.UUID
    mapping_name: str = Field(max_length=256)
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )
    dry_run: bool = Field(default=True)
    scope: str = Field(
        default="all",
        sa_column=Column(String(16), nullable=False, server_default="all"),
    )
    preview_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(f"{PURGE_RUN_TABLE}.id", ondelete="RESTRICT"),
            nullable=True,
            index=True,
        ),
    )
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", max_length=64)
    progress: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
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
    # ``lease_token`` and ``lease_expires_at`` now come from RunLeaseMixin,
    # under the same names every adopting table uses, alongside the clocks
    # they were always missing: heartbeat_at, progress_at and deadline_at.


class TabularOntologyMappingPurgeRunRead(SQLModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    mapping_id: uuid.UUID
    datatable_id: uuid.UUID
    mapping_name: str
    requested_by: Optional[uuid.UUID]
    dry_run: bool
    scope: str = "all"
    preview_run_id: Optional[uuid.UUID]
    status: str
    stage: str
    progress: dict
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
    #: The shared lifecycle view: phase, stalled, seconds since progress,
    #: time to deadline, attempt count, blocked reason. Computed here rather
    #: than at each of the four call sites that build this model, so a purge
    #: that has stopped moving reads as stalled everywhere at once instead of
    #: rendering as a spinner in three places and a stall in the fourth.
    health: Optional[RunHealth] = None

    @model_validator(mode="after")
    def _attach_health(self) -> "TabularOntologyMappingPurgeRunRead":
        # Imported here because the run kind's dispatch function reaches the
        # worker module, and the worker imports this model.
        from backend.modules.ontology.tabular_mapping.purge_runs import (
            MAPPING_PURGE_RUN_KIND,
        )

        object.__setattr__(self, "health", run_health(MAPPING_PURGE_RUN_KIND, self))
        return self


__all__ = [
    "MAPPING_PURGE_SCOPES",
    "MAPPING_PURGE_STATUSES",
    "PURGE_RUN_TABLE",
    "TabularOntologyMappingPurgeRun",
    "TabularOntologyMappingPurgeRunRead",
]
