"""realtime active connection registry

Revision ID: 0132
Revises: 0131
Create Date: 2026-04-30
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0132"
down_revision = "0131"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "realtime_connections",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("socket_id", sqlmodel.sql.sqltypes.AutoString(length=128), nullable=False),
        sa.Column("collab_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_kind", sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("doc_key", sqlmodel.sql.sqltypes.AutoString(length=128), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disconnect_reason", sqlmodel.sql.sqltypes.AutoString(length=128), nullable=True),
        sa.ForeignKeyConstraint(
            ["collab_document_id"], ["collab_documents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("socket_id", name="uq_realtime_connections_socket_id"),
    )
    op.create_index(
        "ix_realtime_connections_active_project",
        "realtime_connections",
        ["tenant_id", "project_id", "disconnected_at"],
    )
    op.create_index(
        "ix_realtime_connections_asset_id",
        "realtime_connections",
        ["asset_id"],
    )
    op.create_index(
        "ix_realtime_connections_collab",
        "realtime_connections",
        ["collab_document_id", "disconnected_at"],
    )
    op.create_index(
        "ix_realtime_connections_disconnected_at",
        "realtime_connections",
        ["disconnected_at"],
    )
    op.create_index("ix_realtime_connections_project_id", "realtime_connections", ["project_id"])
    op.create_index("ix_realtime_connections_tenant_id", "realtime_connections", ["tenant_id"])
    op.create_index("ix_realtime_connections_user_id", "realtime_connections", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_realtime_connections_user_id", table_name="realtime_connections")
    op.drop_index("ix_realtime_connections_tenant_id", table_name="realtime_connections")
    op.drop_index("ix_realtime_connections_project_id", table_name="realtime_connections")
    op.drop_index("ix_realtime_connections_disconnected_at", table_name="realtime_connections")
    op.drop_index("ix_realtime_connections_collab", table_name="realtime_connections")
    op.drop_index("ix_realtime_connections_asset_id", table_name="realtime_connections")
    op.drop_index("ix_realtime_connections_active_project", table_name="realtime_connections")
    op.drop_table("realtime_connections")
