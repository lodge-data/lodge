"""Backfill workflow automation managed-pipeline discriminator.

Revision ID: 0333
Revises: 0332
"""

from __future__ import annotations

from alembic import op

revision = "0333"
down_revision = "0332"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE managed_pipeline_definitions AS definition
        SET workspace_kind = 'workflow_automation'
        WHERE definition.workspace_kind IS NULL
          AND (
            EXISTS (
              SELECT 1
              FROM conversation_workspace_tabs AS tab
              WHERE tab.workspace_kind = 'workflow_automation'
                AND tab.workspace_id = definition.id
            )
            OR EXISTS (
              SELECT 1
              FROM workspace_snapshots AS snapshot
              WHERE snapshot.workspace_kind = 'workflow_automation'
                AND snapshot.workspace_id = definition.id
            )
          )
        """
    )


def downgrade() -> None:
    pass
