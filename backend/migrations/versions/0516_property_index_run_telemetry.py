"""Persist detached property-index run telemetry.

Revision ID: 0516
Revises: 0515
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0516"
down_revision = "0515"
branch_labels = None
depends_on = None

TABLE = "tabular_ontology_property_index_runs"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("active_stage_started_at", sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("active_stage_heartbeat_at", sa.DateTime(timezone=True)))
    op.add_column(
        TABLE,
        sa.Column(
            "telemetry",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column(TABLE, "telemetry")
    op.drop_column(TABLE, "active_stage_heartbeat_at")
    op.drop_column(TABLE, "active_stage_started_at")
