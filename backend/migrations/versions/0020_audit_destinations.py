"""add audit_destinations table for external audit streaming

Revision ID: 0020
Revises: 0019
Create Date: 2026-04-08 20:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: Union[str, None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_destinations",
        sa.Column("id", sa.Uuid(), nullable=False),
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
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("hmac_secret", sa.String(256), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("last_delivery_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_delivery_status", sa.String(16), nullable=True),
        sa.Column("last_delivery_http_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(2048), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_destinations_name", "audit_destinations", ["name"])
    op.create_index("ix_audit_destinations_enabled", "audit_destinations", ["enabled"])


def downgrade() -> None:
    op.drop_index("ix_audit_destinations_enabled", table_name="audit_destinations")
    op.drop_index("ix_audit_destinations_name", table_name="audit_destinations")
    op.drop_table("audit_destinations")
