"""Index the branch change ledger for the paged, sorted read.

The agent branch tool reads the ledger as a filtered page ordered by
(staged desc, resource_kind, display_name, id) on every call. The existing
indexes lead with branch_id + updated_at, so that ordering forced a full sort
of every change in the branch per page.

Built concurrently: prod deploys on merge and agent runs write this table
continuously, so a blocking index build would stall live branch work.

Revision ID: 0399
Revises: 0398
"""

from __future__ import annotations

from alembic import op

revision = "0399"
down_revision = "0398"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_project_branch_changes_page",
            "project_branch_changes",
            ["branch_id", "staged", "resource_kind", "display_name", "id"],
            unique=False,
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_project_branch_changes_page",
            table_name="project_branch_changes",
            postgresql_concurrently=True,
            if_exists=True,
        )
