"""create datatable_schema_snapshots table

Revision ID: 0050
Revises: 0049
Create Date: 2026-04-18 20:40:00.000000

Append-only schema history for datatables. See
``backend/models/datatable_schema_snapshot.py`` for design notes.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0050"
down_revision: Union[str, None] = "0049"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("datatable_schema_snapshots"):
        return
    op.create_table(
        "datatable_schema_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "datatable_id",
            sa.Uuid(),
            sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("schema_snapshot", JSONB(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_datatable_schema_snapshot_table_time",
        "datatable_schema_snapshots",
        ["datatable_id", "captured_at"],
    )
    op.create_index(
        "ix_datatable_schema_snapshot_tenant",
        "datatable_schema_snapshots",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_datatable_schema_snapshot_tenant",
        table_name="datatable_schema_snapshots",
    )
    op.drop_index(
        "ix_datatable_schema_snapshot_table_time",
        table_name="datatable_schema_snapshots",
    )
    op.drop_table("datatable_schema_snapshots")
