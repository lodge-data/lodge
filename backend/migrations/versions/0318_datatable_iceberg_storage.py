"""Add Iceberg storage-engine columns to data tables.

``data_tables.storage_format`` is the engine discriminator (``native`` |
``iceberg``); ``data_table_transactions.iceberg_snapshot_id`` records the
Iceberg snapshot a commit produced (NULL for native Parquet-snapshot commits)
so time-travel reads can pin the scan. Both are additive — ``storage_format``
defaults to ``native`` so every existing row keeps the original engine, and
``iceberg_snapshot_id`` is nullable. No behavior change until the Iceberg
write/read path is enabled.

Revision ID: 0318
Revises: 0317
"""

import sqlalchemy as sa
from alembic import op

revision = "0318"
down_revision = "0317"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "data_tables",
        sa.Column(
            "storage_format",
            sa.String(length=16),
            nullable=False,
            server_default="native",
        ),
    )
    # The application model defaults new rows to "native"; the server_default
    # exists only to backfill existing rows during this ALTER. Drop it so the
    # column's value is always set explicitly by the app going forward.
    op.alter_column("data_tables", "storage_format", server_default=None)
    op.add_column(
        "data_table_transactions",
        sa.Column("iceberg_snapshot_id", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("data_table_transactions", "iceberg_snapshot_id")
    op.drop_column("data_tables", "storage_format")
