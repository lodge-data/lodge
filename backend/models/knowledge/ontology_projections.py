"""Projection-run records for ontology graph writes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin, utcnow


class OntologyProjectionRun(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One bounded projection pass from a source asset into the ontology."""

    __tablename__ = "ontology_projection_runs"
    __table_args__ = (
        Index("ix_ontology_projection_runs_project", "project_id", "started_at"),
        # Keyset pagination for the admin Runs list: newest-first per project.
        Index(
            "ix_ontology_projection_runs_project_started_id",
            "project_id",
            text("started_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_ontology_projection_runs_source",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
            "started_at",
        ),
        Index("ix_ontology_projection_runs_status", "status"),
        Index("ix_ontology_projection_runs_projector", "projector_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    source_asset_kind: str = Field(max_length=64)
    source_asset_id: uuid.UUID
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed: the FK is enforced on delete, so without it removing one
            # materialization sequentially scans this table (migration 0403).
            index=True,
        ),
    )
    source_locator: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    policy_id: Optional[str] = Field(default=None, max_length=128)
    trigger_kind: str = Field(default="manual", max_length=64)
    projector_id: str = Field(max_length=160)
    write_scope: str = Field(max_length=256)
    actor_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    status: str = Field(default="running", max_length=32)
    stage_statuses: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    started_at: datetime = Field(default_factory=utcnow)
    completed_at: Optional[datetime] = Field(default=None)
    failure_summary: Optional[str] = Field(default=None, sa_column=Column(Text))
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Output counts stamped at completion (and re-stamped after an output
    # purge). NULL means "not stamped": serializers fall back to live counts,
    # which also covers rows that predate the columns and still-running runs.
    entity_count: Optional[int] = Field(default=None)
    relationship_count: Optional[int] = Field(default=None)
    entity_contribution_count: Optional[int] = Field(default=None)
    relationship_contribution_count: Optional[int] = Field(default=None)
    property_provenance_count: Optional[int] = Field(default=None)
    entity_profile_count: Optional[int] = Field(default=None)
    proposal_counts: Optional[dict[str, int]] = Field(default=None, sa_column=Column(JSONB))
    # Extraction-funnel integers stamped from the run's funnel dict at
    # completion (document extraction runs only; NULL elsewhere).
    records_extracted: Optional[int] = Field(default=None)
    records_parsed: Optional[int] = Field(default=None)
    entities_bound: Optional[int] = Field(default=None)
    entities_unbound: Optional[int] = Field(default=None)
    relations_parsed: Optional[int] = Field(default=None)
    edges_created: Optional[int] = Field(default=None)


class OntologyProjectionRunRead(SQLModel):
    """Response payload for projection run observability surfaces."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    source_asset_kind: str
    source_asset_id: uuid.UUID
    source_materialization_id: Optional[uuid.UUID]
    source_locator: Optional[dict[str, Any]]
    policy_id: Optional[str]
    trigger_kind: str
    projector_id: str
    write_scope: str
    actor_id: Optional[uuid.UUID]
    status: str
    stage_statuses: dict[str, Any]
    started_at: datetime
    completed_at: Optional[datetime]
    failure_summary: Optional[str]
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


__all__ = ["OntologyProjectionRun", "OntologyProjectionRunRead"]
