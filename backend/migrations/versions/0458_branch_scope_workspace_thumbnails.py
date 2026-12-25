"""Branch-scope captured workspace thumbnails.

Revision ID: 0458
Revises: 0457
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0458"
down_revision = "0457"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_thumbnails",
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_workspace_thumbnails_project_branch_id_project_branches",
        "workspace_thumbnails",
        "project_branches",
        ["project_branch_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_workspace_thumbnails_project_branch_id",
        "workspace_thumbnails",
        ["project_branch_id"],
    )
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
                """
            ).bindparams(workspace_kind=workspace_kind)
        )


def downgrade() -> None:
    op.drop_index(
        "ix_workspace_thumbnails_project_branch_id",
        table_name="workspace_thumbnails",
    )
    op.drop_constraint(
        "fk_workspace_thumbnails_project_branch_id_project_branches",
        "workspace_thumbnails",
        type_="foreignkey",
    )
    op.drop_column("workspace_thumbnails", "project_branch_id")
