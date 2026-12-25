"""Retain validated visual node paths for articulated entity geometry.

Revision ID: 0482
Revises: 0481
Create Date: 2026-08-26 09:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0482"
down_revision = "0481"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "site_model_entity_geometries",
        sa.Column(
            "visual_node_paths",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("site_model_entity_geometries", "visual_node_paths")
