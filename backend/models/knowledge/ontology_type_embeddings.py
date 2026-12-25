"""Persistent cache of type-definition embeddings for the binding fallback.

Type renders were re-embedded for EVERY document (O(types x docs) encoder
calls); this table makes it O(types) per vocabulary change: rows key on the
render hash + encoder version, so an alias/description edit or an encoder
swap invalidates exactly the affected rows. Vectors are stored as JSONB -
matching is in-process Python cosine over the per-pass context cache, never
SQL ANN, so no pgvector column (and no fixed dimension) is needed.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

TYPE_EMBEDDING_KIND_ENTITY = "entity_type"
TYPE_EMBEDDING_KIND_RELATIONSHIP = "relationship_type"


class OntologyTypeEmbedding(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "ontology_type_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "kind",
            "type_name",
            "model_version",
            name="uq_ontology_type_embeddings_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    kind: str = Field(max_length=32)
    type_name: str = Field(max_length=64)
    render_hash: str = Field(max_length=64)
    model_version: str = Field(max_length=128)
    embedding: list[Any] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


__all__ = [
    "OntologyTypeEmbedding",
    "TYPE_EMBEDDING_KIND_ENTITY",
    "TYPE_EMBEDDING_KIND_RELATIONSHIP",
]
