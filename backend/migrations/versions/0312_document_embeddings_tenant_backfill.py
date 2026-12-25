"""Backfill tenant_id into document embedding metadata.

Vector search filters on ``metadata->>'tenant_id'`` (fail-closed tenancy,
see PgVectorStore.search), but embeddings ingested before tenant stamping
carry no tenant_id key — making them invisible to every tenant-scoped
search. In one project that left 20 of 3,061 chunks searchable, and the
agent concluded a 148-document corpus contained no data.

Two repairs, both idempotent:
1. Stamp tenant_id from the owning document for embeddings that lack it.
2. Delete orphaned embeddings whose document row no longer exists — they
   can never be served (their document is gone) and would otherwise sit in
   the index forever.

Embeddings whose document has a NULL tenant_id are left untouched: there is
no authoritative tenant to stamp, and inventing one would leak rows into a
tenant they never belonged to.

Revision ID: 0300
Revises: 0299
"""

import sqlalchemy as sa
from alembic import op

revision = "0312"
down_revision = "0311"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # document_embeddings is created lazily by the vector store at first
    # ingest, not by migrations -- a fresh database that has never ingested
    # documents does not have it, and there is nothing to backfill there.
    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT to_regclass('document_embeddings') IS NOT NULL")
    ).scalar()
    if not exists:
        return
    op.execute(
        """
        UPDATE document_embeddings de
        SET metadata = jsonb_set(de.metadata, '{tenant_id}', to_jsonb(d.tenant_id::text))
        FROM documents d
        WHERE d.id::text = de.metadata->>'document_id'
          AND de.metadata->>'tenant_id' IS NULL
          AND d.tenant_id IS NOT NULL
        """
    )
    op.execute(
        """
        DELETE FROM document_embeddings de
        WHERE NOT EXISTS (
            SELECT 1 FROM documents d
            WHERE d.id::text = de.metadata->>'document_id'
        )
        """
    )


def downgrade() -> None:
    # The deleted orphans are unrecoverable by design; the stamped
    # tenant_id values are correct data and safe to keep on downgrade.
    pass
