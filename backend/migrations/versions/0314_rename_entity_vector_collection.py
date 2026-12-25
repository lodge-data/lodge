"""Rename the runtime entity vector collection out of 0299's way.

``ENTITY_VECTOR_COLLECTION`` was "entity_embeddings", the same table name
migration 0299 creates for the learned entity-resolution embedding store.
The schemas are incompatible: the runtime collection is the PgVectorStore
shape (text id, vector embedding, jsonb metadata, text content) created
lazily by ``ensure_collection``; 0299's table keys on entity_id +
model_version. Wherever 0299 ran first, the runtime collection could never
be created and entity vector search silently no-opped; wherever the
collection existed first (OSS-origin databases), 0299 could not apply.

This migration renames an existing collection-shaped ``entity_embeddings``
table to ``entity_profile_vectors`` (the new constant). The collection
shape is identified by its ``content`` column, which 0299's table lacks.
Databases where 0299 already owns the name are untouched — the renamed
collection is created lazily on first use.

Revision ID: 0314
Revises: 0313
"""

from alembic import op

revision = "0314"
down_revision = "0313"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'entity_embeddings'
                  AND column_name = 'content'
            ) AND NOT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'entity_profile_vectors'
            ) THEN
                ALTER TABLE entity_embeddings RENAME TO entity_profile_vectors;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'entity_profile_vectors'
                  AND column_name = 'content'
            ) AND NOT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'entity_embeddings'
            ) THEN
                ALTER TABLE entity_profile_vectors RENAME TO entity_embeddings;
            END IF;
        END $$;
        """
    )
