"""Find a branch's unsettled changes without walking its whole ledger.

Merge readiness looks for archived entity copies whose change is not committed.
On a branch with millions of committed changes it walked every branch entity.
This partial index holds only the unsettled changes.

Revision ID: 0591
Revises: 0590
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision = "0591"
down_revision = "0590"
branch_labels = None
depends_on = None


def upgrade():
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_unsettled",
        table_name="project_branch_changes",
        columns=["branch_id", "resource_kind", "resource_id"],
        where=sa.text(
            "committed_fingerprint IS NULL "
            "OR after_fingerprint IS DISTINCT FROM committed_fingerprint"
        ),
        expected_fragments=(
            "(branch_id, resource_kind, resource_id)",
            "committed_fingerprint is null",
        ),
    )


def downgrade():
    drop_index_concurrently(op, "ix_project_branch_changes_unsettled")
