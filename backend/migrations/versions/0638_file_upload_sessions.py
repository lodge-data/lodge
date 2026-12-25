"""add resumable chunked upload sessions

Revision ID: 0638
Revises: 0637
Create Date: 2026-10-07 15:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0638"
down_revision = "0637"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_upload_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column(
            "content_type",
            sa.String(length=256),
            nullable=False,
            server_default="application/octet-stream",
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("chunk_bytes", sa.BigInteger(), nullable=False),
        sa.Column("received_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("received_chunks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("file_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["file_id"], ["files.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "status IN ('open', 'completed', 'aborted')",
            name="ck_file_upload_sessions_status",
        ),
        sa.CheckConstraint(
            "size_bytes > 0 AND chunk_bytes > 0 AND received_bytes >= 0 "
            "AND received_bytes <= size_bytes",
            name="ck_file_upload_sessions_byte_bounds",
        ),
    )
    for column in (
        "project_id",
        "project_branch_id",
        "tenant_id",
        "status",
        "file_id",
        "expires_at",
        "created_by",
    ):
        op.create_index(f"ix_file_upload_sessions_{column}", "file_upload_sessions", [column])
    # Tenant row-level security (0635) policed the tables that existed then;
    # a table created afterwards must install its own policy.
    connection = op.get_bind()
    for table in tenant_tables(connection):
        if table.name == "file_upload_sessions":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table("file_upload_sessions")
