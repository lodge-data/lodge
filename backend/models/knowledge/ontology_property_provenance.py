"""Property-level provenance rows for ontology objects."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, Float, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class OntologyPropertyProvenance(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Attribution for one entity or relationship property value.

    Rows intentionally store value fingerprints and source coordinates,
    not copied source payloads. Callers resolve the referenced source asset +
    locator through normal authorization checks when they need a drill-down
    view. The one exception is ``quote``: a value asserted from a document
    keeps the passage its writer cited.
    """

    __tablename__ = "ontology_property_provenance"
    __table_args__ = (
        # ix_ontology_property_prov_entity_property was dropped (0498):
        # nothing predicates on tenant_id-first provenance lookups, so the
        # 474MB index was pure write amplification on the heaviest insert
        # path; entity-keyed reads use ix_ontology_property_prov_entity.
        Index("ix_ontology_property_prov_entity", "entity_id"),
        # ix_ontology_property_prov_relationship_property was dropped (0470):
        # zero lifetime scans — the plain relationship_id index answers every
        # query it was shaped for, and this table takes one insert per entity
        # per property per materialization run.
        Index("ix_ontology_property_prov_relationship", "relationship_id"),
        Index(
            "ix_ontology_property_prov_source",
            "tenant_id",
            "source_kind",
            "source_id",
        ),
        Index(
            "ix_ontology_property_prov_mapping",
            "mapping_id",
            "materialization_run_id",
        ),
        Index("ix_ontology_property_prov_projection_run", "projection_run_id"),
        Index("ix_ontology_property_prov_document", "document_id"),
        # Project deletes cascade by project_id; without this they scan the table.
        Index("ix_ontology_property_prov_project", "project_id"),
        # ix_ontology_property_prov_value was dropped (0498):
        # value_fingerprint is only projected/aggregated in Python, never a
        # predicate, and this table has no ON CONFLICT arbiter.
        Index(
            "ix_ontology_property_prov_tabular_contribution",
            "entity_tabular_contribution_id",
        ),
        Index(
            "ix_ontology_property_prov_document_contribution",
            "entity_document_contribution_id",
        ),
        Index(
            "uq_ontology_property_prov_tabular_entity_property",
            "entity_tabular_contribution_id",
            "property_name",
            "target_kind",
            unique=True,
            postgresql_where=(
                "entity_tabular_contribution_id IS NOT NULL AND target_kind = 'entity_property'"
            ),
        ),
        Index("ix_ontology_prop_prov_branch", "project_branch_id"),
        # FK indexes (0403): each of these FKs is enforced on delete of its
        # parent, and ix_ontology_property_prov_mapping cannot serve the run
        # because mapping_id leads it.
        Index(
            "ix_ontology_property_provenance_materialization_run_id",
            "materialization_run_id",
        ),
        Index("ix_ontology_property_provenance_document_chunk_id", "document_chunk_id"),
        Index("ix_ontology_property_provenance_source_transaction_id", "source_transaction_id"),
    )

    # Redeclared without the mixins' single-column indexes, which the
    # migrations never built (no tenant_id index; the branch index is
    # declared above under its migrated name).
    tenant_id: Optional[uuid.UUID] = Field(default=None)
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="project_branches.id", ondelete="CASCADE"
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    target_kind: str = Field(
        default="entity_property",
        sa_column=Column(String(32), nullable=False),
    )
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=True),
    )
    relationship_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_relationships.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    property_name: str = Field(max_length=256)
    value_fingerprint: str = Field(max_length=64)
    value_type: str = Field(max_length=32)
    # When a sync last wrote a different value here. NULL: not since created_at.
    # ``updated_at`` also moves when only the evidence behind the value does.
    value_changed_at: Optional[datetime] = Field(default=None)
    source_kind: str = Field(max_length=64)
    source_id: uuid.UUID
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    output_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    mapping_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE")),
    )
    materialization_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE")
        ),
    )
    entity_tabular_contribution_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entity_tabular_contributions.id", ondelete="CASCADE")),
    )
    entity_document_contribution_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entity_document_contributions.id", ondelete="CASCADE")),
    )
    source_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_table_transactions.id", ondelete="SET NULL")),
    )
    document_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("documents.id", ondelete="CASCADE")),
    )
    document_chunk_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("document_chunks.id", ondelete="SET NULL")),
    )
    source_columns: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    identity_values: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    emitter: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    confidence: Optional[float] = Field(default=None, sa_column=Column(Float))
    status: str = Field(default="active", max_length=32)
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("ontology_projection_runs.id", ondelete="SET NULL")),
    )
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    review_status: str = Field(default="accepted", max_length=32)
    # A document-backed write keeps the exact passage it cited and the
    # verifier's result for it (status, match offsets, when checked). Every
    # other writer leaves both NULL.
    quote: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    quote_verification: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))


__all__ = ["OntologyPropertyProvenance"]
