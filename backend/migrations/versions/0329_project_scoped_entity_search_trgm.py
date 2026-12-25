"""Add project-scoped trigram index for network entity search.

Revision ID: 0329
Revises: 0328
"""

from alembic import op

revision = "0329"
down_revision = "0328"
branch_labels = None
depends_on = None


INDEX_NAME = "ix_entity_search_terms_project_text_trgm"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gin")
    with op.get_context().autocommit_block():
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME}
            ON entity_search_terms
            USING gin (project_id, lower(search_text) gin_trgm_ops)
            WHERE archived_at IS NULL
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
