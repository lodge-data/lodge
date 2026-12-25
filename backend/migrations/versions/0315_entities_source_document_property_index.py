"""Expression index for source-document provenance lookups.

``entity_source_listing`` resolves an entity's source documents to
url/title by consulting sibling entities extracted from the same
document (``properties->>'__source_document__'``). Without an
expression index that lookup is a project-wide sequential scan on
every entity profile view.

Revision ID: 0315
Revises: 0314
"""

from alembic import op

revision = "0315"
down_revision = "0314"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_entities_project_source_document_prop"


def upgrade() -> None:
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} "
        "ON entities (project_id, (properties->>'__source_document__')) "
        "WHERE properties->>'__source_document__' IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
