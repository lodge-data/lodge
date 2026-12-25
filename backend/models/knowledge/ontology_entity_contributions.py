"""Source-level entity contributions before canonical graph projection."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class OntologyEntityContribution(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One extracted or analyst-coded source mention of a canonical entity.

    This row is intentionally upstream of ``entities``. Document and
    source extractors write these facts first; projection then
    resolves each contribution into the canonical graph through the guarded
    ontology registry.
    """

    __tablename__ = "ontology_entity_contributions"
    __table_args__ = (
        # ``network_graph_signature`` counts rows and takes
        # ``max(updated_at)`` for this project on every network graph
        # projection run; ``updated_at`` is keyed so that aggregate is an
        # index-only scan instead of a heap visit per project row.
        Index(
            "ix_oec_graph_signature_freshness",
            "project_id",
            "tenant_id",
            "updated_at",
        ),
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "source_asset_kind",
            "source_asset_id",
            "write_scope",
            "contribution_key",
            name="uq_ontology_entity_contribution_scope",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_ontology_entity_contrib_source",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
        ),
        # The edit ledger of one entity (lodge_entity_ledger_rows, 0881): a
        # new profile reads it twice, so a profile page reads it 20,000 times.
        Index(
            "ix_oec_ledger_source_asset",
            "source_asset_id",
            "source_asset_kind",
            "write_scope",
        ),
        Index(
            "ix_ontology_entity_contrib_entity",
            "tenant_id",
            "canonical_entity_id",
        ),
        Index(
            "ix_ontology_entity_contrib_canonical_entity",
            "canonical_entity_id",
        ),
        # The newest mention of an entity, for merge_entity's in-order fast path.
        Index(
            "ix_oec_canonical_created",
            "canonical_entity_id",
            "created_at",
            "id",
        ),
        Index(
            "ix_ontology_entity_contrib_run",
            "projection_run_id",
        ),
        Index(
            "ix_oec_document_projected_entity_audit",
            "project_id",
            "tenant_id",
            "canonical_entity_id",
            "entity_type",
            text("(lower(trim(entity_name)))"),
            "source_asset_id",
            postgresql_where=text(
                "source_asset_kind = 'document' "
                "AND status = 'projected' "
                "AND canonical_entity_id IS NOT NULL"
            ),
            postgresql_include=["id"],
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    source_asset_kind: str = Field(max_length=64, index=True)
    source_asset_id: uuid.UUID = Field(index=True)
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
    extractor_id: str = Field(max_length=160)
    entity_type: str = Field(max_length=64)
    entity_name: str = Field(max_length=512)
    entity_properties: dict = Field(default_factory=dict, sa_column=Column(JSONB))
    evidence_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    evidence_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    canonical_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entities.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    status: str = Field(default="extracted", max_length=32)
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


__all__ = ["OntologyEntityContribution"]
