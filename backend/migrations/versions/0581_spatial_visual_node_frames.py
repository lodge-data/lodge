"""persist metric frames for ontology-bound GLB nodes

Revision ID: 0581
Revises: 0580
Create Date: 2026-09-20 07:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0581"
down_revision = "0580"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "site_model_entity_geometries",
        sa.Column(
            "visual_node_frames",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("site_model_entity_geometries", "visual_node_frames")
