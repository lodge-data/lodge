"""Persist source-derived local metric bounds for governed GLB geometry.

Revision ID: 0572
Revises: 0571
"""

import sqlalchemy as sa
from alembic import op

revision = "0572"
down_revision = "0571"
branch_labels = None
depends_on = None


_COLUMNS = (
    "bounds_center_x_m",
    "bounds_center_y_m",
    "bounds_center_z_m",
    "bounds_width_m",
    "bounds_depth_m",
    "bounds_height_m",
)


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column(
            "site_model_entity_geometries",
            sa.Column(name, sa.Float(), nullable=True),
        )
    op.add_column(
        "site_model_entity_geometries",
        sa.Column("bounds_error", sa.String(length=512), nullable=True),
    )
    op.create_check_constraint(
        "ck_site_model_entity_geometry_bounds",
        "site_model_entity_geometries",
        "(bounds_center_x_m IS NULL AND bounds_center_y_m IS NULL "
        "AND bounds_center_z_m IS NULL AND bounds_width_m IS NULL "
        "AND bounds_depth_m IS NULL AND bounds_height_m IS NULL) OR "
        "(bounds_center_x_m IS NOT NULL AND bounds_center_y_m IS NOT NULL "
        "AND bounds_center_z_m IS NOT NULL "
        "AND bounds_center_x_m BETWEEN -1000000 AND 1000000 "
        "AND bounds_center_y_m BETWEEN -1000000 AND 1000000 "
        "AND bounds_center_z_m BETWEEN -1000000 AND 1000000 "
        "AND bounds_width_m > 0 AND bounds_width_m <= 1000000 "
        "AND bounds_depth_m > 0 AND bounds_depth_m <= 1000000 "
        "AND bounds_height_m > 0 AND bounds_height_m <= 1000000 "
        "AND bounds_error IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_site_model_entity_geometry_bounds",
        "site_model_entity_geometries",
        type_="check",
    )
    for name in reversed(_COLUMNS):
        op.drop_column("site_model_entity_geometries", name)
    op.drop_column("site_model_entity_geometries", "bounds_error")
