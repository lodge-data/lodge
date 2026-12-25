"""Bind addressable CAD nodes to ontology entities.

Revision ID: 0573
Revises: 0572
Create Date: 2026-09-18 18:35:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0573"
down_revision = "0572"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "site_model_entity_geometries",
        sa.Column(
            "visual_node_bindings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("site_model_entity_geometries", "visual_node_bindings")
