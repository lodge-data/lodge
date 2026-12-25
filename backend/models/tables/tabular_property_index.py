"""Durable run model for tabular typed-property indexing."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime.contract import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin
from backend.models.tables.tabular_ontology_schemas import TabularOntologyPropertyIndexRunRead

PROPERTY_INDEX_RUN_STATUSES = RunStatusVocabulary(
    queued=("queued_v2", "queued"),
    running="running_v2",
    stalled="stalled_v2",
    claimed_aliases=("running", "stalled"),
    failed="failed",
    terminal=("completed", "failed", "cancelled"),
)


class TabularOntologyPropertyIndexRun(
    UUIDMixin, TimestampMixin, TenantMixin, RunLeaseMixin, SQLModel, table=True
):
    __tablename__ = "tabular_ontology_property_index_runs"
    __table_args__ = (
        Index(
            "uq_tabular_property_index_materialization",
            "materialization_run_id",
            "project_branch_id",
            unique=True,
            postgresql_where=text("is_current"),
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("attempt_count >= 0", name="ck_tabular_property_index_attempt_count"),
        CheckConstraint(
            "status IN ('queued', 'queued_v2', 'running', 'running_v2', "
            "'stalled', 'stalled_v2', 'completed', 'failed', 'cancelled')",
            name="ck_tabular_property_index_status",
        ),
        Index("ix_tabular_property_index_project", "project_id", "status"),
        run_lease_activity_index(__tablename__, PROPERTY_INDEX_RUN_STATUSES),
        run_dispatch_activity_index(__tablename__, PROPERTY_INDEX_RUN_STATUSES),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"), nullable=True, index=True
        ),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"), nullable=False
        )
    )
    materialization_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    is_current: bool = Field(
        default=True, nullable=False, sa_column_kwargs={"server_default": "true"}
    )
    replaces_run_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="tabular_ontology_property_index_runs.id"
    )
    scratch_generation: Optional[uuid.UUID] = Field(default=None)
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", max_length=64)
    rows_processed: int = Field(default=0)
    rows_total: int = Field(default=0)
    cursor_entity_id: Optional[uuid.UUID] = Field(default=None)
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    cancel_requested_at: Optional[datetime] = Field(default=None, index=True)
    completed_at: Optional[datetime] = Field(default=None, index=True)
    active_stage_started_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    active_stage_heartbeat_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    telemetry: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )

    @property
    def health(self) -> Any:
        from backend.core.runtime import run_health
        from backend.modules.ontology.tabular_mapping.property_index_runs import (
            PROPERTY_INDEX_RUN_KIND,
        )

        return run_health(PROPERTY_INDEX_RUN_KIND, self)


__all__ = [
    "PROPERTY_INDEX_RUN_STATUSES",
    "TabularOntologyPropertyIndexRun",
    "TabularOntologyPropertyIndexRunRead",
]


class TabularPropertyIndexWorkEntity(SQLModel, table=True):
    """Certified entity selection retained independently of disposable preparation scratch."""

    __tablename__ = "tabular_property_index_work_entities"

    materialization_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    generation: uuid.UUID = Field(primary_key=True)
    entity_id: uuid.UUID = Field(primary_key=True)
