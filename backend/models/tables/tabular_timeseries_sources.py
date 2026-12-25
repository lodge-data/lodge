"""Normalized DataTable-backed time-series source references."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class EntityTimeSeriesPropertyDefinition(
    UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True
):
    """Pinned property metadata, stored once per mapping configuration."""

    __tablename__ = "entity_timeseries_property_definitions"
    __table_args__ = (
        Index(
            "uq_entity_ts_property_definition",
            "mapping_id",
            "project_branch_id",
            "definition_fingerprint",
            "property_name",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_entity_ts_property_definitions_mapping", "mapping_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("project_branches.id", ondelete="CASCADE"), nullable=True),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"), nullable=False
        )
    )
    definition_fingerprint: str = Field(max_length=64)
    property_name: str = Field(max_length=128)
    timestamp_column: str = Field(max_length=128)
    value_column: str = Field(max_length=128)
    value_type: str = Field(max_length=32)
    shadow: str = Field(default="latest", max_length=32)


class EntityTimeSeriesSourceRef(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One entity/source identity bucket for a time-series mapping."""

    __tablename__ = "entity_timeseries_source_refs"
    __table_args__ = (
        # Compaction finds a layered member's rows by label (layered Main).
        Index(
            "ix_entity_ts_source_refs_branch_label",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        Index(
            "uq_entity_ts_source_ref",
            "entity_id",
            "mapping_id",
            "project_branch_id",
            "identity_filter_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_ts_source_refs_mapping_branch_id", "mapping_id", "project_branch_id", "id"
        ),
        Index("ix_entity_ts_source_refs_datatable", "datatable_id"),
        Index("ix_entity_ts_source_refs_entity", "entity_id"),
        # Project deletes cascade by project_id; without this they scan the table.
        Index("ix_entity_ts_source_refs_project", "project_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("project_branches.id", ondelete="CASCADE"), nullable=True),
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"), nullable=False
        )
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False)
    )
    definition_fingerprint: str = Field(max_length=64)
    identity_filter_key: str = Field(max_length=512)
    identity_filter: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class EntityTimeSeriesSourceRefCoverage(
    UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True
):
    """Published marker proving a mapping branch has complete source refs."""

    __tablename__ = "entity_timeseries_source_ref_coverage"
    __table_args__ = (
        Index(
            "uq_entity_ts_source_ref_coverage",
            "mapping_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_entity_ts_source_ref_coverage_mapping", "mapping_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("project_branches.id", ondelete="CASCADE"), nullable=True),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"), nullable=False
        )
    )
    materialization_run_id: uuid.UUID | None = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="SET NULL"),
            nullable=True,
        )
    )
    definition_fingerprint: str = Field(max_length=64)
    source_count: int = Field(default=0)
    definition_count: int = Field(default=0)


__all__ = [
    "EntityTimeSeriesPropertyDefinition",
    "EntityTimeSeriesSourceRef",
    "EntityTimeSeriesSourceRefCoverage",
]
