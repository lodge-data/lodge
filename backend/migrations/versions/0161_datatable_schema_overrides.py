"""add schema_overrides to data_tables for type override workflow

Revision ID: 0161
Revises: 0160
Create Date: 2026-05-03 21:45:00.000000

Operator-supplied per-column type overrides apply on the next transaction.
`_detect_pg_type` infers from the pandas dtype; one stray malformed cell can
turn an integer column into TEXT. Overrides live here as a JSONB dict, and the
ingest path consults them before falling back to inference.

Nullable on existing rows so the column is metadata-only on the legacy
DataTables; an empty / NULL dict is the no-override default.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0161"
down_revision: Union[str, None] = "0160"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("data_tables", "schema_overrides"):
        op.add_column(
            "data_tables",
            sa.Column("schema_overrides", postgresql.JSONB(), nullable=True),
        )


def downgrade() -> None:
    if _has_column("data_tables", "schema_overrides"):
        op.drop_column("data_tables", "schema_overrides")
