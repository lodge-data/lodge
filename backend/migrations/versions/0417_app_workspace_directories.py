"""Persist explicit directories for React app workspaces.

Revision ID: 0417
Revises: 0416
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0417"
down_revision = "0416"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "app_workspaces",
        sa.Column(
            "source_directories",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.execute(
        "UPDATE app_workspaces SET source_directories = '[\"src\"]'::jsonb "
        "WHERE source_files ? 'src/main.tsx'"
    )
    op.execute("DROP TRIGGER trg_app_workspaces_provenance_guard ON app_workspaces")
    op.execute(
        """
        CREATE TRIGGER trg_app_workspaces_provenance_guard
        BEFORE UPDATE OF source_files, source_directories, dependencies
        ON app_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('app_workspace', 'id')
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_app_workspaces_provenance_guard ON app_workspaces")
    op.execute(
        """
        CREATE TRIGGER trg_app_workspaces_provenance_guard
        BEFORE UPDATE OF source_files, dependencies
        ON app_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('app_workspace', 'id')
        """
    )
    op.drop_column("app_workspaces", "source_directories")
