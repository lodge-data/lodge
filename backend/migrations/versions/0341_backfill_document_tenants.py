"""Backfill documents.tenant_id from the owning project.

Documents predate tenancy and were created with tenant_id NULL while their
projects are tenanted. Every tenant-scoped read that trusted the document's
tenant (ontology contract compile, resolution-contract lookup, batch scope)
silently missed tenanted configuration rows, degrading extraction to
entities-only and hiding resolution contracts entirely. Creation paths now
stamp the project tenant at birth; this backfills the historical rows.

Revision ID: 0341
Revises: 0340
"""

from alembic import op

revision = "0341"
down_revision = "0340"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE documents d
        SET tenant_id = p.tenant_id
        FROM projects p
        WHERE d.project_id = p.id
          AND d.tenant_id IS NULL
          AND p.tenant_id IS NOT NULL
        """
    )


def downgrade() -> None:
    # Irreversible data repair: the pre-backfill NULLs carried no information
    # (they were an artifact of pre-tenancy ingestion), so there is nothing
    # meaningful to restore.
    pass
