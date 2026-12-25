"""Widen entity embeddings to 1024 dims for modern Matryoshka encoders.

The original 384-dim column was a premature commitment to a small base.
Current evidence (Matryoshka representation learning + MTEB) puts the
recall/storage sweet spot at 768-1024: a model trained with an MRL loss
front-loads information into early dimensions, so 1024 stored values can
be truncated to 768/512/256 for free if a later gate justifies it, while
384 leaves recall on the table. The default base is now a 1024-native
MRL encoder (Qwen3-Embedding-0.6B class).

The column is empty in every environment (no encoder has been trained or
served yet — that work is gated on GPU quota), so the column and its
HNSW index are dropped and recreated at the new width rather than
migrated in place.

Revision ID: 0302
Revises: 0301
"""

from alembic import op

revision = "0302"
down_revision = "0301"
branch_labels = None
depends_on = None

NEW_DIMENSION = 1024
OLD_DIMENSION = 384


def _rebuild(dimension: int) -> None:
    op.execute("DROP INDEX IF EXISTS ix_entity_embeddings_hnsw")
    op.execute("ALTER TABLE entity_embeddings DROP COLUMN IF EXISTS embedding")
    op.execute(
        f"ALTER TABLE entity_embeddings ADD COLUMN embedding vector({dimension}) NOT NULL"
    )
    op.execute(
        """
        CREATE INDEX ix_entity_embeddings_hnsw
        ON entity_embeddings USING hnsw (embedding vector_cosine_ops)
        """
    )


def upgrade() -> None:
    _rebuild(NEW_DIMENSION)


def downgrade() -> None:
    _rebuild(OLD_DIMENSION)
