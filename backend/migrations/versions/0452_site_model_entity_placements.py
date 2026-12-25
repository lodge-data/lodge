"""Add time-indexed ontology entity placements inside site models."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0452"
down_revision = "0451"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "site_model_entity_placements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("site_model_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("x_m", sa.Float(), nullable=False),
        sa.Column("y_m", sa.Float(), nullable=False),
        sa.Column("z_m", sa.Float(), nullable=False),
        sa.Column("geometry_kind", sa.String(length=32), nullable=False),
        sa.Column("width_m", sa.Float(), nullable=False),
        sa.Column("depth_m", sa.Float(), nullable=False),
        sa.Column("height_m", sa.Float(), nullable=False),
        sa.Column("roll_degrees", sa.Float(), nullable=False),
        sa.Column("pitch_degrees", sa.Float(), nullable=False),
        sa.Column("yaw_degrees", sa.Float(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("projection_run_id", sa.Uuid(), nullable=False),
        sa.Column("projector_id", sa.String(length=160), nullable=False),
        sa.Column("write_scope", sa.String(length=256), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_model_id"], ["site_model_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["ontology_projection_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "x_m BETWEEN -1000000 AND 1000000 "
            "AND y_m BETWEEN -1000000 AND 1000000 "
            "AND z_m BETWEEN -1000000 AND 1000000",
            name="ck_site_model_placement_metric_bounds",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_site_model_placement_confidence",
        ),
        sa.CheckConstraint(
            "review_status IN ('accepted','proposed','rejected','superseded','manual_asserted')",
            name="ck_site_model_placement_review_status",
        ),
        sa.CheckConstraint(
            "geometry_kind IN ('box')",
            name="ck_site_model_placement_geometry_kind",
        ),
        sa.CheckConstraint(
            "width_m > 0 AND width_m <= 1000000 "
            "AND depth_m > 0 AND depth_m <= 1000000 "
            "AND height_m > 0 AND height_m <= 1000000",
            name="ck_site_model_placement_dimensions",
        ),
        sa.CheckConstraint(
            "roll_degrees BETWEEN -360 AND 360 "
            "AND pitch_degrees BETWEEN -360 AND 360 "
            "AND yaw_degrees BETWEEN -360 AND 360",
            name="ck_site_model_placement_orientation",
        ),
    )
    op.create_index(
        "ix_site_model_placement_model_entity_time",
        "site_model_entity_placements",
        ["site_model_id", "entity_id", "observed_at"],
    )
    op.create_index(
        "ix_site_model_placement_project",
        "site_model_entity_placements",
        ["project_id"],
    )
    op.create_index(
        "ix_site_model_entity_placements_project_branch_id",
        "site_model_entity_placements",
        ["project_branch_id"],
    )
    op.create_index(
        "uq_site_model_entity_placement_observation",
        "site_model_entity_placements",
        ["site_model_id", "entity_id", "observed_at", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_table("site_model_entity_placements")
