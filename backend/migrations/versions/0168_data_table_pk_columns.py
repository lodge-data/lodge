"""Add pk_columns to data_tables for upsert merge keys

Revision ID: 0168
Revises: 0167
Create Date: 2026-05-04 16:50:00.000000

Phase H of the tabular plan. ``commit_upsert`` needs to know which
column(s) to merge on. This migration adds an optional ``pk_columns``
JSONB column to ``data_tables`` that stores the default merge key as
a list of column names; per-call overrides through the
``key_columns`` argument win when provided.

Modeled after Iceberg's ``DataFile.equality_ids`` (which stores
column field-ids) — we use names instead of ids since Lodge's column
IDs are positional today (Phase K will introduce stable column ids
for schema evolution). NULL means "no default merge key declared",
which forces every ``commit_upsert`` caller to pass ``key_columns``
explicitly.

Idempotent: re-running the migration is a no-op via ``IF NOT EXISTS``
on the column add.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0168"
down_revision: Union[str, None] = "0167"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("data_tables", "pk_columns"):
        op.add_column(
            "data_tables",
            sa.Column(
                "pk_columns",
                postgresql.JSONB(),
                nullable=True,
            ),
        )


def downgrade() -> None:
    if _has_column("data_tables", "pk_columns"):
        op.drop_column("data_tables", "pk_columns")
