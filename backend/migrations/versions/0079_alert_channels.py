"""create alert_channels + alert_deliveries tables

Revision ID: 0079
Revises: 0078
Create Date: 2026-04-24 02:35:00.000000

Operator-facing outbound alert routing on top of the SLO
signal. One row per webhook destination; a delivery ledger for
dedup + audit.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0079"
down_revision: Union[str, None] = "0078"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("alert_channels"):
        op.create_table(
            "alert_channels",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("url", sa.String(length=2048), nullable=False),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column(
                "min_severity",
                sa.String(length=16),
                nullable=False,
                server_default="info",
            ),
            sa.Column("auth_token_encrypted", sa.String(length=2048), nullable=True),
            sa.Column("auth_header_name", sa.String(length=64), nullable=True),
            sa.Column("description", sa.String(length=512), nullable=True),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "tenant_id",
                "name",
                name="uq_alert_channel_name",
                postgresql_nulls_not_distinct=True,
            ),
        )

    if not _has_table("alert_deliveries"):
        op.create_table(
            "alert_deliveries",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "channel_id",
                sa.Uuid(),
                sa.ForeignKey("alert_channels.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("fingerprint", sa.String(length=128), nullable=False),
            sa.Column("severity", sa.String(length=16), nullable=False),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status_code", sa.Integer(), nullable=True),
            sa.Column("error", sa.String(length=512), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index(
            "ix_alert_deliveries_channel_fingerprint",
            "alert_deliveries",
            ["channel_id", "fingerprint", "created_at"],
        )


def downgrade() -> None:
    if _has_table("alert_deliveries"):
        op.drop_index(
            "ix_alert_deliveries_channel_fingerprint",
            table_name="alert_deliveries",
        )
        op.drop_table("alert_deliveries")
    if _has_table("alert_channels"):
        op.drop_table("alert_channels")
