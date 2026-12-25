"""Reviewable ontology graph fact proposals."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, CheckConstraint, Column, Float, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_REJECTED,
    REVIEW_STATUS_SUPERSEDED,
)

GRAPH_FACT_KIND_RELATIONSHIP = "relationship"
GRAPH_FACT_KIND_PROFILE_FACT = "profile_fact"
GRAPH_FACT_KINDS: tuple[str, ...] = (
    GRAPH_FACT_KIND_RELATIONSHIP,
    GRAPH_FACT_KIND_PROFILE_FACT,
)

GRAPH_FACT_PROPOSAL_STATUSES: tuple[str, ...] = (
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_REJECTED,
    REVIEW_STATUS_SUPERSEDED,
    REVIEW_STATUS_MANUAL_ASSERTED,
)


class OntologyGraphFactProposal(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One auditable proposed, accepted, rejected, or manual ontology fact.

    This table is the review boundary for facts that should not write directly
    into the canonical graph: inferred relationships, low-confidence
    deterministic outputs, profile facts, and operator-authored assertions.
    Acceptance writes through the normal guarded ontology services, while this
    row remains the durable decision record.
    """

    __tablename__ = "ontology_graph_fact_proposals"
    __table_args__ = (
        Index(
            "uq_ontology_graph_fact_proposals_key",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "proposal_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_ontology_graph_fact_proposals_status",
            "tenant_id",
            "project_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_ontology_graph_fact_proposals_target_entity",
            "tenant_id",
            "project_id",
            "target_entity_id",
        ),
        Index(
            "ix_ontology_graph_fact_proposals_relationship_target",
            "tenant_id",
            "project_id",
            "from_entity_id",
            "to_entity_id",
            "relationship_type",
        ),
        Index("ix_ontology_graph_fact_proposals_from_entity", "from_entity_id"),
        Index("ix_ontology_graph_fact_proposals_to_entity", "to_entity_id"),
        Index("ix_ontology_graph_fact_proposals_target_entity_id", "target_entity_id"),
        Index("ix_ontology_graph_fact_proposals_relationship", "relationship_id"),
        Index(
            "ix_ontology_graph_fact_proposals_relationship_contribution",
            "relationship_contribution_id",
        ),
        Index("ix_ontology_graph_fact_proposals_projection_run", "projection_run_id"),
        Index(
            "ix_ontology_graph_fact_proposals_source",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
        ),
        CheckConstraint(
            "fact_kind IN ('relationship','profile_fact')",
            name="ck_ontology_graph_fact_proposals_fact_kind",
        ),
        CheckConstraint(
            "status IN ('proposed','accepted','rejected','superseded','manual_asserted')",
            name="ck_ontology_graph_fact_proposals_status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    proposal_key: str = Field(max_length=512)
    fact_kind: str = Field(max_length=64)
    status: str = Field(default=REVIEW_STATUS_PROPOSED, max_length=32)
    protected: bool = Field(default=True, sa_column=Column(Boolean, nullable=False))

    title: str = Field(max_length=256)
    rationale: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    proposed_payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    current_payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    accepted_payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    review_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )

    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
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
    source_locator: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    evidence_locator: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    evidence_summary: Optional[str] = Field(default=None, sa_column=Column(Text))

    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("ontology_projection_runs.id", ondelete="SET NULL")),
    )
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    confidence: Optional[float] = Field(default=None, sa_column=Column(Float))

    target_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    from_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    to_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    relationship_type: Optional[str] = Field(default=None, max_length=64)
    relationship_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_relationships.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    relationship_contribution_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_relationship_contributions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    property_name: Optional[str] = Field(default=None, max_length=256)
    proposed_value: Optional[Any] = Field(default=None, sa_column=Column(JSONB))
    current_value: Optional[Any] = Field(default=None, sa_column=Column(JSONB))

    proposed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    decided_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    decided_at: Optional[datetime] = Field(default=None)
    decision_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    superseded_by_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_graph_fact_proposals.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = [
    "GRAPH_FACT_KIND_PROFILE_FACT",
    "GRAPH_FACT_KIND_RELATIONSHIP",
    "GRAPH_FACT_KINDS",
    "GRAPH_FACT_PROPOSAL_STATUSES",
    "OntologyGraphFactProposal",
]
