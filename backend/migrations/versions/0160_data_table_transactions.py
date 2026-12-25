"""create data_table_transactions and add live_transaction_id pointer

Revision ID: 0160
Revises: 0159
Create Date: 2026-05-03 21:30:00.000000

This migration introduces a per-transaction commit ledger so every materialization of a
DataTable is durably recorded with a Parquet snapshot in object storage.
The live Postgres projection stays the query path for now; this migration
adds the ledger and the `live_transaction_id` pointer used by transaction-aware
read paths.

Idempotent column / table checks so a re-run on a half-applied DB is a
no-op rather than a duplicate-table error.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0160"
down_revision: Union[str, None] = "0159"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_table("data_table_transactions"):
        op.create_table(
            "data_table_transactions",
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
                "parent_transaction_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("transaction_type", sa.String(length=16), nullable=False),
            sa.Column("parquet_object_key", sa.String(length=512), nullable=False),
            sa.Column("row_count", sa.Integer, nullable=False, server_default="0"),
            sa.Column("committed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column(
                "committed_by",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "schema_snapshot",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
            sa.Column("idempotency_key", sa.String(length=128), nullable=False),
            sa.Column("message", sa.Text, nullable=True),
        )
        op.create_index(
            "ix_data_table_transactions_datatable_id",
            "data_table_transactions",
            ["datatable_id"],
        )
        op.create_index(
            "ix_data_table_transactions_parent_transaction_id",
            "data_table_transactions",
            ["parent_transaction_id"],
        )
        op.create_index(
            "ix_data_table_transactions_committed_by",
            "data_table_transactions",
            ["committed_by"],
        )
        op.create_index(
            "ix_data_table_transactions_tenant_id",
            "data_table_transactions",
            ["tenant_id"],
        )
        op.create_index(
            "ix_data_table_transactions_idempotency_key",
            "data_table_transactions",
            ["idempotency_key"],
        )
        op.create_index(
            "ix_data_table_transactions_datatable_committed",
            "data_table_transactions",
            ["datatable_id", "committed_at"],
        )
        op.create_unique_constraint(
            "uq_dtt_datatable_idempotency",
            "data_table_transactions",
            ["datatable_id", "idempotency_key"],
        )

    if not _has_column("data_tables", "live_transaction_id"):
        op.add_column(
            "data_tables",
            sa.Column(
                "live_transaction_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )


def downgrade() -> None:
    if _has_column("data_tables", "live_transaction_id"):
        op.drop_column("data_tables", "live_transaction_id")
    if _has_table("data_table_transactions"):
        op.drop_table("data_table_transactions")
