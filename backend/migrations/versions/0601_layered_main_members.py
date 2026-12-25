"""Layered merge: mark layered members; index the rows it plans from.

A row in ``project_main_member_layers`` marks a member as a layered merge's:
its rows are Main in every layered table, while a membership merge's member is
Main only in the merge-in-place tables (docs/architecture/project-branch-layered-main.md).
Existing members are membership members.

A new table, not a column on ``project_main_members``: every statement that
reads a layered table also reads ``project_main_members``, and long
materialization transactions hold that share lock for minutes, so the
ACCESS EXCLUSIVE lock an ``ALTER TABLE`` needs is never granted within the
migration lock timeout (the first version of this migration stalled every
deploy on it). ``CREATE TABLE`` locks only the referenced key briefly
(SHARE ROW EXCLUSIVE for the foreign key), which readers do not conflict with.

The three partial indexes let the layered merge plan from the changes instead
of the branch: copy-on-write working copies in the change ledger, and commit
entries a merge applies per change (edits of Main rows, deletions, non-graph
resources) in snapshot and delta trees. All are built CONCURRENTLY.

Revision ID: 0601
Revises: 0600
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.idempotent_ddl import (
    create_index_if_missing,
    create_table_if_missing,
)

revision = "0601"
down_revision = "0600"
branch_labels = None
depends_on = None

_WORKING_COPY = "resource_id <> logical_resource_id"
_PER_CHANGE = (
    "(resource_id <> logical_resource_id OR change_type = 'deleted' "
    "OR resource_kind NOT IN ('entity', 'relationship'))"
)
_PER_CHANGE_FRAGMENT = "(resource_id <> logical_resource_id)"


def upgrade() -> None:
    create_table_if_missing(
        op,
        "project_main_member_layers",
        sa.Column(
            "branch_id",
            sa.Uuid(),
            sa.ForeignKey("project_main_members.branch_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    create_index_if_missing(
        op, "ix_project_main_member_layers_tenant_id", "project_main_member_layers", ["tenant_id"]
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_working_copies",
        table_name="project_branch_changes",
        columns=["branch_id", "resource_kind", "resource_id"],
        include=["logical_resource_id", "change_type"],
        where=sa.text(_WORKING_COPY),
        expected_fragments=(
            "using btree (branch_id, resource_kind, resource_id)",
            "include (logical_resource_id, change_type)",
            "where (resource_id <> logical_resource_id)",
        ),
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_commit_entries_per_change",
        table_name="project_branch_commit_entries",
        columns=["commit_id", "resource_kind", "resource_id"],
        where=sa.text(_PER_CHANGE),
        expected_fragments=(
            "using btree (commit_id, resource_kind, resource_id)",
            _PER_CHANGE_FRAGMENT,
        ),
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_commit_entries_delta_per_change",
        table_name="project_branch_commit_entries",
        columns=["branch_id", "commit_seq", "resource_kind", "resource_id"],
        where=sa.text(f"commit_seq IS NOT NULL AND {_PER_CHANGE}"),
        expected_fragments=(
            "using btree (branch_id, commit_seq, resource_kind, resource_id)",
            _PER_CHANGE_FRAGMENT,
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, "ix_project_branch_commit_entries_delta_per_change")
    drop_index_concurrently(op, "ix_project_branch_commit_entries_per_change")
    drop_index_concurrently(op, "ix_project_branch_changes_working_copies")
    op.drop_table("project_main_member_layers")
