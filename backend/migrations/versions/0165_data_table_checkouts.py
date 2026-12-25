"""create data_table_checkouts

Revision ID: 0165
Revises: 0164
Create Date: 2026-05-04 03:30:00.000000

Each (user, datatable) gets at most one row recording which
branch they are currently working on. The agent SQL path reads
checkouts to apply per-table branch overrides on read; the
frontend sidebar drives create/update.

Mirrors ``qualitative_checkouts``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0165"
down_revision: Union[str, None] = "0164"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def upgrade() -> None:
    if not _has_table("data_table_checkouts"):
        op.create_table(
            "data_table_checkouts",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "datatable_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "branch_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_table_branches.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "transaction_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey(
                    "data_table_transactions.id",
                    ondelete="SET NULL",
                ),
                nullable=True,
            ),
            sa.Column(
                "status",
                sa.String(length=32),
                nullable=False,
                server_default="clean",
            ),
            sa.UniqueConstraint(
                "datatable_id",
                "user_id",
                name="uq_data_table_checkout_datatable_user",
            ),
            sa.CheckConstraint(
                "status IN ('clean', 'dirty', 'detached')",
                name="ck_data_table_checkout_status",
            ),
        )
        op.create_index(
            "ix_data_table_checkouts_datatable_id",
            "data_table_checkouts",
            ["datatable_id"],
        )
        op.create_index(
            "ix_data_table_checkouts_user_id",
            "data_table_checkouts",
            ["user_id"],
        )
        op.create_index(
            "ix_data_table_checkouts_branch_id",
            "data_table_checkouts",
            ["branch_id"],
        )
        op.create_index(
            "ix_data_table_checkouts_transaction_id",
            "data_table_checkouts",
            ["transaction_id"],
        )
        op.create_index(
            "ix_data_table_checkouts_tenant_id",
            "data_table_checkouts",
            ["tenant_id"],
        )
        op.create_index(
            "ix_data_table_checkouts_datatable_branch",
            "data_table_checkouts",
            ["datatable_id", "branch_id"],
        )


def downgrade() -> None:
    if _has_table("data_table_checkouts"):
        op.drop_table("data_table_checkouts")
