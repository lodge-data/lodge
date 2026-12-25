"""add typed uncertainty to spatial transform claims

Revision ID: 0578
Revises: 0577
Create Date: 2026-09-20 00:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0578"
down_revision = "0577"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "spatial_frame_transforms",
        sa.Column("uncertainty", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        "ck_spatial_frame_transform_uncertainty_object",
        "spatial_frame_transforms",
        "uncertainty IS NULL OR jsonb_typeof(uncertainty) = 'object'",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_spatial_frame_transform_uncertainty_object",
        "spatial_frame_transforms",
        type_="check",
    )
    op.drop_column("spatial_frame_transforms", "uncertainty")
