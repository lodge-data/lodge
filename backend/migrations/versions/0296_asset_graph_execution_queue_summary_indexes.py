"""Add queue summary indexes for asset graph executions.

Revision ID: 0296
Revises: 0295
Create Date: 2026-06-09

Million-page ontology projection runs can leave hundreds of thousands of
document-scoped ``entities`` executions in the durable queue. Operators need
aggregate counts and due/running age signals without materializing every
partition row, so the admin execution summary needs composite queue indexes
instead of relying on single-column status scans.
"""

from __future__ import annotations

from alembic import op

revision = "0296"
down_revision = "0295"
branch_labels = None
depends_on = None


_QUEUE_DUE_INDEX = "ix_asset_graph_exec_tenant_status_next_updated"
_QUEUE_GROUP_INDEX = "ix_asset_graph_exec_tenant_asset_source_status"
_TABLE = "asset_graph_executions"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _QUEUE_DUE_INDEX,
            _TABLE,
            ["tenant_id", "status", "next_attempt_at", "updated_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            _QUEUE_GROUP_INDEX,
            _TABLE,
            ["tenant_id", "asset_key", "source", "status"],
            postgresql_concurrently=True,
            postgresql_include=[
                "created_at",
                "next_attempt_at",
                "last_started_at",
                "updated_at",
            ],
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _QUEUE_GROUP_INDEX,
            table_name=_TABLE,
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            _QUEUE_DUE_INDEX,
            table_name=_TABLE,
            postgresql_concurrently=True,
            if_exists=True,
        )
