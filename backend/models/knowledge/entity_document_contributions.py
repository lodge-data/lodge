"""Per-document contributions to entity graph rows."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class EntityDocumentContribution(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Attribution for one document's contribution to entity state.

    Entity extraction is convergent/merge-oriented, so rerunning a
    document needs a durable way to remove that document's old
    contribution before applying the fresh one.
    """

    __tablename__ = "entity_document_contributions"
    __table_args__ = (
        # ``network_graph_signature`` counts rows and takes
        # ``max(updated_at)`` for this project on every network graph
        # projection run; ``updated_at`` is keyed so that aggregate is an
        # index-only scan instead of a heap visit per project row.
        Index(
            "ix_edc_graph_signature_freshness",
            "project_id",
            "tenant_id",
            "updated_at",
        ),
        # Partial indexes, not plain constraints. This table holds two
        # mutually exclusive row shapes -- an entity contribution leaves
        # relationship_id NULL, a relationship contribution leaves entity_id
        # NULL -- so a whole-table unique over either column collapses every
        # row of the other shape for a document. NULLS NOT DISTINCT still
        # applies to project_branch_id, so two Main-branch rows
        # collide and branch isolation holds; the WHERE clause keeps the other
        # shape out of the index. Mirrors migration 0393.
        Index(
            "uq_entity_doc_contrib_entity",
            "tenant_id",
            "project_branch_id",
            "document_id",
            "entity_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
        Index(
            "uq_entity_doc_contrib_relationship",
            "tenant_id",
            "project_branch_id",
            "document_id",
            "relationship_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("relationship_id IS NOT NULL"),
        ),
        Index(
            "ix_entity_doc_contrib_document",
            "tenant_id",
            "document_id",
        ),
        Index(
            "ix_entity_doc_contrib_entity",
            "tenant_id",
            "entity_id",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    document_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    relationship_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_relationships.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    mention_count: int = Field(default=0)
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            index=True,
        ),
    )
    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed: the FK is enforced on delete, so without it removing one
            # materialization sequentially scans this table (migration 0403).
            index=True,
        ),
    )
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    output_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    confidence: Optional[float] = Field(default=None)
    review_status: str = Field(default="accepted", max_length=32)


__all__ = ["EntityDocumentContribution"]
