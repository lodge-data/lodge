"""Move workspace captures a merge left behind onto their workspace's branch.

A merge promotes a branch-created workspace to Main under its own id, but
captures stayed on the branch. From Main the upload could not see that row and
inserted a second capture for the same workspace, which the global
``uq_workspace_thumbnail_target`` key rejected on every retry. Merges now
relabel the capture with its workspace; this repairs the rows earlier merges
stranded. It touches only captures whose label differs from their workspace's.

Revision ID: 0612
Revises: 0611
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0612"
down_revision = "0611"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for workspace_kind, table_name in (
        ("app", "app_workspaces"),
        ("network", "network_workspaces"),
        ("ontology", "ontology_workspaces"),
        ("spreadsheet", "spreadsheet_workspaces"),
    ):
        op.execute(
            sa.text(
                f"""
                UPDATE workspace_thumbnails AS thumbnail
                SET project_branch_id = workspace.project_branch_id
                FROM {table_name} AS workspace
                WHERE thumbnail.workspace_kind = :workspace_kind
                  AND thumbnail.workspace_id = workspace.id
                  AND thumbnail.project_branch_id
                      IS DISTINCT FROM workspace.project_branch_id
                """
            ).bindparams(workspace_kind=workspace_kind)
        )


def downgrade() -> None:
    # The stranded labels were the defect; there is nothing to restore.
    pass
