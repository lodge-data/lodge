"""Raw ontology observations and source-backed watcher state.

These tables sit between open-world extraction and the governed ontology
registry. Crawlers can store complete source-grounded observations without
minting new canonical fields or relationship types, while the resolver records
which observations were safely mapped to existing registry vocabulary.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

OBSERVATION_ENTITY_TYPE = "entity_type"
OBSERVATION_ENTITY_PROPERTY = "entity_property"
OBSERVATION_RELATIONSHIP_TYPE = "relationship_type"

RESOLUTION_RESOLVED = "resolved"
RESOLUTION_UNRESOLVED = "unresolved"

WATCHER_FRESH = "fresh"
WATCHER_STALE = "stale"
WATCHER_FAILED = "failed"
WATCHER_NEEDS_REVIEW = "needs_review"


class OntologyRawObservation(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One extracted raw field/type/predicate before or after resolution.

    ``raw_value`` and locators intentionally remain unbounded JSONB/Text rather
    than previews. Silent truncation would make governance review and watcher
    replay incorrect.
    """

    __tablename__ = "ontology_raw_observations"
    __table_args__ = (
        Index(
            "ix_ontology_raw_obs_project_kind_status",
            "tenant_id",
            "project_id",
            "observation_kind",
            "resolution_status",
        ),
        Index(
            "ix_ontology_raw_obs_project_normalized",
            "tenant_id",
            "project_id",
            "observation_kind",
            "normalized_name",
        ),
        Index(
            "ix_ontology_raw_obs_source",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
        ),
        Index("ix_ontology_raw_obs_cluster", "project_id", "cluster_key"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    observation_kind: str = Field(max_length=64)
    raw_name: str = Field(max_length=512)
    normalized_name: str = Field(max_length=512)
    raw_value: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    value_type: Optional[str] = Field(default=None, max_length=64)
    context: str = Field(default="", sa_column=Column(Text, nullable=False, server_default=""))
    table_path: Optional[str] = Field(default=None, max_length=512)
    nearby_labels: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    entity_type_name: Optional[str] = Field(default=None, max_length=64)
    from_entity_type: Optional[str] = Field(default=None, max_length=64)
    to_entity_type: Optional[str] = Field(default=None, max_length=64)
    source_asset_kind: str = Field(max_length=64)
    source_asset_id: uuid.UUID
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed because the FK is enforced on delete: without it, removing
            # one materialization sequentially scans this table. Six such FKs
            # turned a 2,000-row purge into a 45-minute one (migration 0403).
            index=True,
        ),
    )
    materialization_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="SET NULL")
        ),
    )
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("ontology_projection_runs.id", ondelete="SET NULL")),
    )
    canonical_target_kind: Optional[str] = Field(default=None, max_length=64)
    canonical_entity_type: Optional[str] = Field(default=None, max_length=64)
    canonical_property_name: Optional[str] = Field(default=None, max_length=128)
    canonical_relationship_type: Optional[str] = Field(default=None, max_length=64)
    resolution_status: str = Field(default=RESOLUTION_UNRESOLVED, max_length=32)
    confidence: Optional[float] = Field(default=None)
    candidate_summary: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    cluster_key: Optional[str] = Field(default=None, max_length=128)
    extractor: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Rebind sweep state: parked payloads re-projected into the graph without
    # a new extraction. Outcome is categorical: projected /
    # skipped_missing_endpoint / skipped_payload_insufficient.
    projected_at: Optional[datetime] = Field(default=None)
    projection_outcome: Optional[str] = Field(default=None, max_length=32)
    recovered_projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
        ),
    )


class OntologySourceWatcher(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Refresh state for one source-backed resolved ontology target."""

    __tablename__ = "ontology_source_watchers"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "watch_key",
            name="uq_ontology_source_watcher_scope",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_ontology_source_watchers_source",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
        ),
        Index(
            "ix_ontology_source_watchers_project_status",
            "tenant_id",
            "project_id",
            "status",
        ),
        Index("ix_ontology_source_watchers_observation", "observation_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    watch_key: str = Field(max_length=64)
    observation_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("ontology_raw_observations.id", ondelete="SET NULL")),
    )
    source_asset_kind: str = Field(max_length=64)
    source_asset_id: uuid.UUID
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    source_locator_fingerprint: str = Field(max_length=64)
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed because the FK is enforced on delete: without it, removing
            # one materialization sequentially scans this table. Six such FKs
            # turned a 2,000-row purge into a 45-minute one (migration 0403).
            index=True,
        ),
    )
    materialization_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="SET NULL")
        ),
    )
    target_kind: str = Field(max_length=64)
    target_entity_id: Optional[uuid.UUID] = Field(default=None)
    target_relationship_id: Optional[uuid.UUID] = Field(default=None)
    target_entity_type: Optional[str] = Field(default=None, max_length=64)
    target_property_name: Optional[str] = Field(default=None, max_length=128)
    target_relationship_type: Optional[str] = Field(default=None, max_length=64)
    status: str = Field(default=WATCHER_FRESH, max_length=32)
    last_source_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_table_transactions.id", ondelete="SET NULL")),
    )
    last_checked_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime()))
    last_refreshed_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime()))
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    refresh_reason: Optional[str] = Field(default=None, max_length=256)


__all__ = [
    "OBSERVATION_ENTITY_PROPERTY",
    "OBSERVATION_ENTITY_TYPE",
    "OBSERVATION_RELATIONSHIP_TYPE",
    "RESOLUTION_RESOLVED",
    "RESOLUTION_UNRESOLVED",
    "WATCHER_FAILED",
    "WATCHER_FRESH",
    "WATCHER_NEEDS_REVIEW",
    "WATCHER_STALE",
    "OntologyRawObservation",
    "OntologySourceWatcher",
]
