"""Index documents that wait for a search model.

The pending-embedding sweep looks for these every few minutes. They are a
small slice of ``documents``, so a partial index keeps that lookup off a
full table scan.

Revision ID: 0867_pending_embedding_idx
Revises: 0866_multiple_data_map_tabs
"""

import sqlalchemy as sa
from alembic import op

revision = "0867_pending_embedding_idx"
down_revision = "0866_multiple_data_map_tabs"
branch_labels = None
depends_on = None

_NAME = "ix_documents_pending_embedding_tenant"
# Live project documents only: the sweep never queues a deleted or
# project-less one, so those never sit in the index.
_PREDICATE = (
    "processing_status = 'pending_embedding' AND deleted_at IS NULL AND project_id IS NOT NULL"
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _NAME,
            "documents",
            ["tenant_id", "updated_at"],
            unique=False,
            postgresql_where=sa.text(_PREDICATE),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _NAME,
            table_name="documents",
            postgresql_concurrently=True,
            if_exists=True,
        )
