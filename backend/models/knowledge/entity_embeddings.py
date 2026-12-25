"""Per-entity embeddings backing ANN candidate blocking.

One row per (entity, model_version). The rendered-text hash keeps
refreshes idempotent; the cosine HNSW index is set at the current width
in migration 0302 (test schemas built from metadata run exact KNN, which
is correct just slower). Dimension is 1024 for the M2 mention-encoder
family: a Matryoshka-trained encoder front-loads information into the
early dimensions, so 1024 can be truncated to 768/512/256 for free if a
recall gate later justifies a smaller store.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, ForeignKey, Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

EMBEDDING_DIMENSION = 1024


class EntityEmbedding(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "entity_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "entity_id",
            "model_version",
            "project_branch_id",
            name="uq_entity_embeddings_entity_model",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_embeddings_scope",
            "tenant_id",
            "project_id",
            "entity_type_name",
            "model_version",
            "project_branch_id",
        ),
        Index(
            "ix_entity_embeddings_project_branch_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        Index(
            "ix_entity_embeddings_inference_request",
            "inference_request_id",
            postgresql_where=text("inference_request_id IS NOT NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    entity_type_name: str = Field(max_length=64)
    model_version: str = Field(max_length=128)
    rendered_hash: str = Field(max_length=64)
    inference_request_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "model_inference_requests.id",
                name="fk_entity_embeddings_inference_request",
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    embedding: Any = Field(sa_column=Column(Vector(EMBEDDING_DIMENSION), nullable=False))
