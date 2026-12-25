"""add DataTable.archived_parquet_key column

Revision ID: 0089
Revises: 0088
Create Date: 2026-04-26 03:35:00.000000

Persists the object-storage key under which a snapshot of the
table's rows (in parquet) is stored. The admin archive endpoint
writes the parquet blob to the configured object-storage backend
and stamps this column.

Existing tables stay ``NULL`` here. Operators run the archive
helper explicitly when they want a cold-storage snapshot — there
is no batch-archival sweep.

Additive only: nullable column, no index (operators read by
DataTable PK), no constraint. Idempotent guard mirrors the rest
of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0089"
down_revision: Union[str, None] = "0088"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("data_tables", "archived_parquet_key"):
        op.add_column(
            "data_tables",
            sa.Column(
                "archived_parquet_key",
                sa.String(length=512),
                nullable=True,
            ),
        )


def downgrade() -> None:
    if _has_column("data_tables", "archived_parquet_key"):
        op.drop_column("data_tables", "archived_parquet_key")
