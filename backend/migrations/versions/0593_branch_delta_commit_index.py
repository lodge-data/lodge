"""Seek a branch's delta commit entries by resource and seq.

Format 2 commit trees are read as ``branch_id`` plus a seq range, and each new
commit finds the live entry it replaces by resource key. Format 1 snapshot rows
have no ``commit_seq`` and are left out of the index, so it holds only delta
rows and builds without indexing the existing snapshots.

Revision ID: 0593
Revises: 0592
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision = "0593"
down_revision = "0592"
branch_labels = None
depends_on = None


def upgrade():
    ensure_index_concurrently(
        op,
        index_name="uq_project_branch_commit_entries_delta",
        table_name="project_branch_commit_entries",
        columns=["branch_id", "resource_kind", "resource_id", "commit_seq"],
        unique=True,
        where=sa.text("commit_seq IS NOT NULL"),
        expected_fragments=(
            "unique index",
            "(branch_id, resource_kind, resource_id, commit_seq)",
            "commit_seq is not null",
        ),
    )


def downgrade():
    drop_index_concurrently(op, "uq_project_branch_commit_entries_delta")
