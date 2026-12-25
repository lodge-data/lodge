"""Separate immutable entity geometry from time-indexed spatial frame transforms."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0453"
down_revision = "0452"
branch_labels = None
depends_on = None


def _scope_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("site_model_id", sa.Uuid(), nullable=False),
    ]


def _scope_constraints() -> list[sa.ForeignKeyConstraint | sa.PrimaryKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_model_id"], ["site_model_versions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    ]


def _create_legacy_placement_table() -> None:
    op.create_table(
        "site_model_entity_placements",
        *_scope_columns(),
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
        *_scope_constraints(),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["ontology_projection_runs.id"], ondelete="CASCADE"
        ),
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
            "geometry_kind IN ('box')", name="ck_site_model_placement_geometry_kind"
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


def upgrade() -> None:
    connection = op.get_bind()
    changing_geometry = connection.execute(
        sa.text(
            """
            SELECT 1
            FROM site_model_entity_placements
            GROUP BY site_model_id, entity_id, project_branch_id
            HAVING count(DISTINCT ROW(geometry_kind, width_m, depth_m, height_m)) > 1
            LIMIT 1
            """
        )
    ).first()
    if changing_geometry is not None:
        raise RuntimeError(
            "Cannot migrate time-varying entity geometry into an immutable site-model version"
        )

    op.create_table(
        "site_model_entity_geometries",
        *_scope_columns(),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("geometry_kind", sa.String(length=32), nullable=False),
        sa.Column("source_file_id", sa.Uuid(), nullable=True),
        sa.Column("source_content_hash", sa.String(length=128), nullable=True),
        sa.Column("storage_path", sa.String(length=512), nullable=True),
        sa.Column("width_m", sa.Float(), nullable=True),
        sa.Column("depth_m", sa.Float(), nullable=True),
        sa.Column("height_m", sa.Float(), nullable=True),
        sa.Column("projection_run_id", sa.Uuid(), nullable=False),
        sa.Column("projector_id", sa.String(length=160), nullable=False),
        sa.Column("write_scope", sa.String(length=256), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        *_scope_constraints(),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_file_id"], ["files.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["ontology_projection_runs.id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "geometry_kind IN ('box','glb')", name="ck_site_model_entity_geometry_kind"
        ),
        sa.CheckConstraint(
            "(geometry_kind = 'box' AND source_file_id IS NULL "
            "AND storage_path IS NULL AND width_m IS NOT NULL "
            "AND depth_m IS NOT NULL AND height_m IS NOT NULL) "
            "OR (geometry_kind = 'glb' AND source_file_id IS NOT NULL "
            "AND source_content_hash IS NOT NULL AND storage_path IS NOT NULL "
            "AND width_m IS NULL AND depth_m IS NULL AND height_m IS NULL)",
            name="ck_site_model_entity_geometry_payload",
        ),
        sa.CheckConstraint(
            "width_m IS NULL OR (width_m > 0 AND width_m <= 1000000)",
            name="ck_site_model_entity_geometry_width",
        ),
        sa.CheckConstraint(
            "depth_m IS NULL OR (depth_m > 0 AND depth_m <= 1000000)",
            name="ck_site_model_entity_geometry_depth",
        ),
        sa.CheckConstraint(
            "height_m IS NULL OR (height_m > 0 AND height_m <= 1000000)",
            name="ck_site_model_entity_geometry_height",
        ),
        sa.CheckConstraint(
            "review_status IN ('accepted','proposed','rejected','superseded','manual_asserted')",
            name="ck_site_model_entity_geometry_review_status",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_site_model_entity_geometry_confidence",
        ),
    )
    op.create_index(
        "uq_site_model_entity_geometry",
        "site_model_entity_geometries",
        ["site_model_id", "entity_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_site_model_entity_geometries_project_branch_id",
        "site_model_entity_geometries",
        ["project_branch_id"],
    )

    op.create_table(
        "spatial_frame_transforms",
        *_scope_columns(),
        sa.Column("child_entity_id", sa.Uuid(), nullable=False),
        sa.Column("parent_entity_id", sa.Uuid(), nullable=False),
        sa.Column("x_m", sa.Float(), nullable=False),
        sa.Column("y_m", sa.Float(), nullable=False),
        sa.Column("z_m", sa.Float(), nullable=False),
        sa.Column("qx", sa.Float(), nullable=False),
        sa.Column("qy", sa.Float(), nullable=False),
        sa.Column("qz", sa.Float(), nullable=False),
        sa.Column("qw", sa.Float(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("projection_run_id", sa.Uuid(), nullable=False),
        sa.Column("projector_id", sa.String(length=160), nullable=False),
        sa.Column("write_scope", sa.String(length=256), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        *_scope_constraints(),
        sa.ForeignKeyConstraint(["child_entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["projection_run_id"], ["ontology_projection_runs.id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "child_entity_id <> parent_entity_id",
            name="ck_spatial_frame_transform_distinct_frames",
        ),
        sa.CheckConstraint(
            "x_m BETWEEN -1000000 AND 1000000 "
            "AND y_m BETWEEN -1000000 AND 1000000 "
            "AND z_m BETWEEN -1000000 AND 1000000",
            name="ck_spatial_frame_transform_metric_bounds",
        ),
        sa.CheckConstraint(
            "qx BETWEEN -1 AND 1 AND qy BETWEEN -1 AND 1 "
            "AND qz BETWEEN -1 AND 1 AND qw BETWEEN -1 AND 1",
            name="ck_spatial_frame_transform_quaternion_components",
        ),
        sa.CheckConstraint(
            "qx * qx + qy * qy + qz * qz + qw * qw BETWEEN 0.999999 AND 1.000001",
            name="ck_spatial_frame_transform_unit_quaternion",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_spatial_frame_transform_confidence",
        ),
        sa.CheckConstraint(
            "review_status IN ('accepted','proposed','rejected','superseded','manual_asserted')",
            name="ck_spatial_frame_transform_review_status",
        ),
    )
    op.create_index(
        "ix_spatial_frame_transform_model_child_time",
        "spatial_frame_transforms",
        ["site_model_id", "child_entity_id", "observed_at"],
    )
    op.create_index(
        "ix_spatial_frame_transforms_project_branch_id",
        "spatial_frame_transforms",
        ["project_branch_id"],
    )
    op.create_index(
        "uq_spatial_frame_transform_observation",
        "spatial_frame_transforms",
        ["site_model_id", "child_entity_id", "observed_at", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )

    op.execute(
        sa.text(
            """
            INSERT INTO site_model_entity_geometries (
                id, created_at, updated_at, tenant_id, project_branch_id,
                project_id, site_model_id, entity_id, geometry_kind,
                width_m, depth_m, height_m, projection_run_id, projector_id,
                write_scope, confidence, review_status
            )
            SELECT DISTINCT ON (p.site_model_id, p.entity_id)
                gen_random_uuid(), p.created_at, p.updated_at, p.tenant_id,
                p.project_branch_id, p.project_id, p.site_model_id, p.entity_id,
                'box', p.width_m, p.depth_m, p.height_m, p.projection_run_id,
                p.projector_id, p.write_scope, p.confidence, p.review_status
            FROM site_model_entity_placements p
            ORDER BY p.site_model_id, p.entity_id, p.observed_at DESC NULLS LAST
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO spatial_frame_transforms (
                id, created_at, updated_at, tenant_id, project_branch_id,
                project_id, site_model_id, child_entity_id, parent_entity_id,
                x_m, y_m, z_m, qx, qy, qz, qw, observed_at,
                projection_run_id, projector_id, write_scope, confidence,
                review_status
            )
            SELECT
                p.id, p.created_at, p.updated_at, p.tenant_id,
                p.project_branch_id, p.project_id, p.site_model_id, p.entity_id,
                m.facility_entity_id, p.x_m, p.y_m, p.z_m,
                sin(radians(p.roll_degrees) / 2) * cos(radians(p.pitch_degrees) / 2)
                    * cos(radians(p.yaw_degrees) / 2)
                    - cos(radians(p.roll_degrees) / 2) * sin(radians(p.pitch_degrees) / 2)
                    * sin(radians(p.yaw_degrees) / 2),
                cos(radians(p.roll_degrees) / 2) * sin(radians(p.pitch_degrees) / 2)
                    * cos(radians(p.yaw_degrees) / 2)
                    + sin(radians(p.roll_degrees) / 2) * cos(radians(p.pitch_degrees) / 2)
                    * sin(radians(p.yaw_degrees) / 2),
                cos(radians(p.roll_degrees) / 2) * cos(radians(p.pitch_degrees) / 2)
                    * sin(radians(p.yaw_degrees) / 2)
                    - sin(radians(p.roll_degrees) / 2) * sin(radians(p.pitch_degrees) / 2)
                    * cos(radians(p.yaw_degrees) / 2),
                cos(radians(p.roll_degrees) / 2) * cos(radians(p.pitch_degrees) / 2)
                    * cos(radians(p.yaw_degrees) / 2)
                    + sin(radians(p.roll_degrees) / 2) * sin(radians(p.pitch_degrees) / 2)
                    * sin(radians(p.yaw_degrees) / 2),
                p.observed_at, p.projection_run_id, p.projector_id,
                p.write_scope, p.confidence, p.review_status
            FROM site_model_entity_placements p
            JOIN site_model_versions m ON m.id = p.site_model_id
            """
        )
    )
    op.drop_table("site_model_entity_placements")


def downgrade() -> None:
    connection = op.get_bind()
    nested = connection.execute(
        sa.text(
            """
            SELECT 1
            FROM spatial_frame_transforms t
            JOIN site_model_versions m ON m.id = t.site_model_id
            WHERE t.parent_entity_id <> m.facility_entity_id
            LIMIT 1
            """
        )
    ).first()
    if nested is not None:
        raise RuntimeError("Cannot downgrade while nested spatial frame transforms exist")
    unsupported_geometry = connection.execute(
        sa.text(
            """
            SELECT 1
            FROM site_model_entity_geometries g
            WHERE g.geometry_kind <> 'box'
               OR NOT EXISTS (
                    SELECT 1
                    FROM spatial_frame_transforms t
                    WHERE t.site_model_id = g.site_model_id
                      AND t.child_entity_id = g.entity_id
                      AND t.project_branch_id IS NOT DISTINCT FROM g.project_branch_id
               )
            UNION ALL
            SELECT 1
            FROM spatial_frame_transforms t
            WHERE NOT EXISTS (
                SELECT 1
                FROM site_model_entity_geometries g
                WHERE g.site_model_id = t.site_model_id
                  AND g.entity_id = t.child_entity_id
                  AND g.project_branch_id IS NOT DISTINCT FROM t.project_branch_id
            )
            LIMIT 1
            """
        )
    ).first()
    if unsupported_geometry is not None:
        raise RuntimeError(
            "Cannot downgrade entity geometry or transforms that the legacy placement table "
            "cannot represent"
        )

    _create_legacy_placement_table()
    op.execute(
        sa.text(
            """
            INSERT INTO site_model_entity_placements (
                id, created_at, updated_at, tenant_id, project_branch_id,
                project_id, site_model_id, entity_id, x_m, y_m, z_m,
                geometry_kind, width_m, depth_m, height_m, roll_degrees,
                pitch_degrees, yaw_degrees, observed_at, projection_run_id,
                projector_id, write_scope, confidence, review_status
            )
            SELECT
                t.id, t.created_at, t.updated_at, t.tenant_id,
                t.project_branch_id, t.project_id, t.site_model_id,
                t.child_entity_id, t.x_m, t.y_m, t.z_m, 'box', g.width_m,
                g.depth_m, g.height_m,
                degrees(atan2(
                    2 * (t.qw * t.qx + t.qy * t.qz),
                    1 - 2 * (t.qx * t.qx + t.qy * t.qy)
                )),
                degrees(asin(greatest(-1, least(1,
                    2 * (t.qw * t.qy - t.qz * t.qx)
                )))),
                degrees(atan2(
                    2 * (t.qw * t.qz + t.qx * t.qy),
                    1 - 2 * (t.qy * t.qy + t.qz * t.qz)
                )),
                t.observed_at,
                t.projection_run_id, t.projector_id, t.write_scope,
                t.confidence, t.review_status
            FROM spatial_frame_transforms t
            JOIN site_model_entity_geometries g
              ON g.site_model_id = t.site_model_id
             AND g.entity_id = t.child_entity_id
            WHERE g.geometry_kind = 'box'
            """
        )
    )
    op.drop_table("spatial_frame_transforms")
    op.drop_table("site_model_entity_geometries")
