"""Reserve ontology extraction recovery deliveries.

Revision ID: 0509
Revises: 0508
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0509"
down_revision = "0508"
branch_labels = None
depends_on = None

TABLE = "ontology_extraction_batches"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("dispatch_reservation_token", sa.Uuid(), nullable=True))
    op.add_column(
        TABLE,
        sa.Column("dispatch_reserved_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        TABLE,
        sa.Column("recovery_dispatch_count", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column(TABLE, "recovery_dispatch_count")
    op.drop_column(TABLE, "dispatch_reserved_until")
    op.drop_column(TABLE, "dispatch_reservation_token")
