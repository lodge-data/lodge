"""Consolidated entity profile read model."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin, utcnow


class EntityProfile(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Materialized display profile for one canonical entity.

    The raw entity row and source/provenance contribution tables remain the
    audit trail. This table is the derived read model consumers can use for
    display fields, normalized claims, conflict state, and user-edit precedence.
    """

    __tablename__ = "entity_profiles"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "entity_id",
            name="uq_entity_profiles_entity",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_entity_profiles_project", "tenant_id", "project_id"),
        Index("ix_entity_profiles_entity", "entity_id"),
        Index("ix_entity_profiles_freshness", "tenant_id", "project_id", "freshness_status"),
        Index("ix_entity_profiles_projection_run", "projection_run_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
    )
    display_name: str = Field(max_length=512)
    summary: str = Field(default="", sa_column=Column(Text, nullable=False, server_default=""))
    profile_properties: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    claim_groups: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    conflicts: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    provenance_summary: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    source_counts: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    generated_fields: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    user_overrides: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: Fields written by governed operations, kept apart from both the source
    #: properties and human overrides because the three have different owners.
    #:
    #: Source properties live in ``Entity.properties``, which tabular
    #: materialization owns and rewrites -- its cleanup pass deletes any key
    #: not declared by a mapping, so an operation-written ``review_status``
    #: stored there is purged on the next run. Human overrides win over both:
    #: an automation must never quietly overwrite a person's correction.
    #:
    #: Shape mirrors ``user_overrides``: ``{"properties": {...}, "provenance":
    #: {field: {"operation_run_id": ..., "actor_id": ..., "written_at": ...}}}``.
    action_writeback: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    user_override_fields: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    freshness_status: str = Field(default="fresh", max_length=32)
    source_fingerprint: str = Field(max_length=64)
    materialized_at: datetime = Field(default_factory=utcnow)
    last_source_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime()))
    last_user_edit_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime()))
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["EntityProfile"]
