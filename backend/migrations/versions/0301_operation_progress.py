"""Out-of-band progress rows for long-running ontology operations.

Revision ID: 0301
Revises: 0300
"""

from alembic import op

revision = "0301"
down_revision = "0300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE operation_progress (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id UUID NULL,
            project_id UUID NULL,
            operation_kind VARCHAR(64) NOT NULL,
            operation_id UUID NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'running',
            stage VARCHAR(128) NOT NULL DEFAULT '',
            stages_completed INTEGER NOT NULL DEFAULT 0,
            detail VARCHAR(512) NOT NULL DEFAULT '',
            completed_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_operation_progress_operation
                UNIQUE (operation_kind, operation_id)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_operation_progress_scope
        ON operation_progress (tenant_id, project_id, operation_kind)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS operation_progress")
