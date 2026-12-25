"""Source-level relationship contributions before canonical graph publication."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class OntologyRelationshipContribution(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One source-backed assertion that a relationship exists.

    Deterministic and inferred relationship projectors write contribution rows
    first, then bind accepted rows to the canonical ``entity_relationships``
    edge. The unique scope keeps reruns idempotent while allowing multiple
    sources to support the same canonical edge.
    """

    __tablename__ = "ontology_relationship_contributions"
    __table_args__ = (
        # ``network_graph_signature`` counts rows and takes
        # ``max(updated_at)`` for this project on every network graph
        # projection run; ``updated_at`` is keyed so that aggregate is an
        # index-only scan instead of a heap visit per project row. This
        # replaces ``ix_ontology_relationship_contrib_project_updated``
        # (0272), which was built for the same counter but omitted
        # ``tenant_id`` -- the counter's tenant predicate then forced a heap
        # visit per project row, so the planner scanned instead.
        # ``project_branch_id`` is INCLUDEd for the network source digest
        # (0863), which also filters on the owning branch.
        Index(
            "ix_orc_graph_signature_freshness",
            "project_id",
            "tenant_id",
            "updated_at",
            postgresql_include=["project_branch_id"],
        ),
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "source_asset_kind",
            "source_asset_id",
            "write_scope",
            "contribution_key",
            name="uq_ontology_relationship_contribution_scope",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_ontology_relationship_contrib_source",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
        ),
        Index(
            "ix_ontology_relationship_contrib_run",
            "projection_run_id",
        ),
        # A layered merge rebases or evicts the contributions of a relationship
        # working copy by ``relationship_id`` (``merge_layered_batches``).
        Index(
            "ix_ontology_relationship_contrib_relationship",
            "relationship_id",
        ),
        # Purge and contribution upkeep find an entity's contributions by
        # endpoint. Unindexed, each lookup scans the whole table.
        Index("ix_ontology_relationship_contrib_from_entity", "from_entity_id"),
        Index("ix_ontology_relationship_contrib_to_entity", "to_entity_id"),
        Index(
            "ix_ontology_relationship_contrib_scope",
            "tenant_id",
            "projector_id",
            "write_scope",
            "id",
        ),
        # ``polarity`` and ``projector_id`` are INCLUDEd, not keyed, for the
        # edge evidence-class anti-EXISTS in
        # ``backend/core/network/projections/evidence.py``: that probe filters
        # on both, once per relationship on every projection materialization,
        # and without them every candidate row needs a heap fetch. Keying them
        # instead would widen the tree for no other reader.
        Index(
            "ix_rel_contrib_status_rel_endpoints",
            "project_id",
            "tenant_id",
            "status",
            "relationship_id",
            postgresql_include=[
                "evidence_locator",
                "source_locator",
                "polarity",
                "projector_id",
                # The cross-project child read policy reads both endpoints.
                "from_entity_id",
                "to_entity_id",
            ],
        ),
        Index(
            "ix_rel_contrib_active_bound_endpoints",
            "project_id",
            "tenant_id",
            "relationship_id",
            postgresql_include=["from_entity_id", "to_entity_id"],
            postgresql_where=text("status = 'active' AND relationship_id IS NOT NULL"),
        ),
        Index(
            "ix_rel_contrib_active_unbound_integrity",
            "project_id",
            "tenant_id",
            postgresql_where=text("status = 'active' AND relationship_id IS NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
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
    contribution_key: str = Field(max_length=512)
    relationship_type: str = Field(max_length=64)
    relationship_properties: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    evidence_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    evidence_summary: Optional[str] = Field(default=None, sa_column=Column(Text))
    from_entity_id: Optional[uuid.UUID] = Field(default=None)
    to_entity_id: Optional[uuid.UUID] = Field(default=None)
    relationship_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PG_UUID(as_uuid=True),
            nullable=True,
        ),
    )
    status: str = Field(default="active", max_length=32)
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            index=True,
        ),
    )
    output_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    confidence: Optional[float] = Field(default=None)
    review_status: str = Field(default="accepted", max_length=32)
    # asserted | negated | uncertain. A negated contribution is a DENIAL: the
    # document asserts the relationship does NOT hold. Denials are never edges --
    # the projected EntityRelationship is derived from net polarity at write time,
    # combining the writing document's relations with the current edge state
    # (net-asserted -> edge; net-negated with no existing edge -> queryable negative
    # fact; asserted+negated, or a denial against an existing edge -> Fact Review).
    # Carried in the contribution key so an asserted and a negated contribution for
    # the same triple coexist rather than overwrite. The server_default mirrors
    # migration 0334 so COPY-based bulk writers that omit polarity (every writer
    # but the single-pass denial path produces only asserted relationships) get
    # "asserted", and the metadata-created schema matches the migrated schema.
    polarity: str = Field(
        default="asserted",
        max_length=32,
        sa_column_kwargs={"server_default": "asserted"},
    )


__all__ = ["OntologyRelationshipContribution"]
