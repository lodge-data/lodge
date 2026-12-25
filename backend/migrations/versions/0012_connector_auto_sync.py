"""add connector auto-sync columns

Revision ID: 0012
Revises: 0011
Create Date: 2026-04-06 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "connector_configs",
        sa.Column(
            "auto_sync_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "connector_configs",
        sa.Column("sync_interval_minutes", sa.Integer(), nullable=True),
    )
    op.add_column(
        "connector_configs",
        sa.Column("next_sync_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "connector_configs",
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "connector_configs",
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "connector_configs",
        sa.Column("last_error_kind", sa.String(64), nullable=True),
    )
    # Partial index — most rows will have auto_sync_enabled=false, so the
    # scheduler scan only needs to look at the small subset that's enabled.
    op.create_index(
        "ix_connector_configs_next_sync_at",
        "connector_configs",
        ["next_sync_at"],
        postgresql_where=sa.text("auto_sync_enabled = true"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_connector_configs_next_sync_at",
        table_name="connector_configs",
    )
    op.drop_column("connector_configs", "last_error_kind")
    op.drop_column("connector_configs", "last_error_at")
    op.drop_column("connector_configs", "consecutive_failures")
    op.drop_column("connector_configs", "next_sync_at")
    op.drop_column("connector_configs", "sync_interval_minutes")
    op.drop_column("connector_configs", "auto_sync_enabled")
