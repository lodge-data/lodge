"""Seek staged branch changes in resource-key order.

A commit copies its tree in resource-key batches. Without this index the staged
input of every batch walks the branch's whole change ledger to find the few
staged rows, which made each batch cost O(ledger).

Revision ID: 0587
Revises: 0586
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision = "0587"
down_revision = "0586"
branch_labels = None
depends_on = None


def upgrade():
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_staged_resource",
        table_name="project_branch_changes",
        columns=["branch_id", "resource_kind", "resource_id"],
        where=sa.text("staged IS TRUE"),
        expected_fragments=("(branch_id, resource_kind, resource_id)", "staged is true"),
    )


def downgrade():
    drop_index_concurrently(op, "ix_project_branch_changes_staged_resource")
