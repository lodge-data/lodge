"""Entity embeddings for ANN candidate blocking.

One row per (entity, model_version): the rendered-text hash makes
refreshes idempotent, and the HNSW index serves cosine KNN for the
``embedding_ann`` blocking rule. Dimension is fixed at 384 (the M2
mention-encoder family); a future encoder with a different dimension
ships as a new column/table migration, not a silent change.

Revision ID: 0299
Revises: 0298
"""

from alembic import op

revision = "0299"
down_revision = "0298"
branch_labels = None
depends_on = None

EMBEDDING_DIMENSION = 384


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        f"""
        CREATE TABLE entity_embeddings (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NULL,
            project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            entity_id UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
            entity_type_name VARCHAR(64) NOT NULL,
            model_version VARCHAR(128) NOT NULL,
            rendered_hash VARCHAR(64) NOT NULL,
            embedding vector({EMBEDDING_DIMENSION}) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_entity_embeddings_entity_model UNIQUE (entity_id, model_version)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_entity_embeddings_scope
        ON entity_embeddings (tenant_id, project_id, entity_type_name, model_version)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_entity_embeddings_hnsw
        ON entity_embeddings USING hnsw (embedding vector_cosine_ops)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS entity_embeddings")
