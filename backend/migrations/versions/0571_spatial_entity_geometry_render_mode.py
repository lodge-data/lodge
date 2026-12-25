"""Declare when entity geometry participates in source-model overlays.

Revision ID: 0571
Revises: 0570
"""

import sqlalchemy as sa
from alembic import op

revision = "0571"
down_revision = "0570"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "site_model_entity_geometries",
        sa.Column(
            "render_mode",
            sa.String(length=32),
            nullable=False,
            server_default="overlay_and_reconstruction",
        ),
    )
    op.create_check_constraint(
        "ck_site_model_entity_geometry_render_mode",
        "site_model_entity_geometries",
        "render_mode IN ('overlay_and_reconstruction','reconstruction_only')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_site_model_entity_geometry_render_mode",
        "site_model_entity_geometries",
        type_="check",
    )
    op.drop_column("site_model_entity_geometries", "render_mode")
