"""Retain spatial observations before identity resolution."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0464"
down_revision: Union[str, None] = "0463"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "spatial_observation_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("site_model_id", sa.Uuid(), nullable=False),
        sa.Column("source_operation_run_id", sa.Uuid(), nullable=False),
        sa.Column("frame_entity_id", sa.Uuid(), nullable=False),
        sa.Column("observer_entity_id", sa.Uuid(), nullable=True),
        sa.Column("resolved_entity_id", sa.Uuid(), nullable=True),
        sa.Column("detection_id", sa.String(length=128), nullable=True),
        sa.Column("resolution_status", sa.String(length=16), nullable=False),
        sa.Column("identity_candidates", postgresql.JSONB(), nullable=False),
        sa.Column("x_m", sa.Float(), nullable=False),
        sa.Column("y_m", sa.Float(), nullable=False),
        sa.Column("z_m", sa.Float(), nullable=False),
        sa.Column("qx", sa.Float(), nullable=False),
        sa.Column("qy", sa.Float(), nullable=False),
        sa.Column("qz", sa.Float(), nullable=False),
        sa.Column("qw", sa.Float(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("source_locator", postgresql.JSONB(), nullable=False),
        sa.Column("claim_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "resolution_status IN ('resolved','ambiguous')",
            name="ck_spatial_observation_evidence_resolution_status",
        ),
        sa.CheckConstraint(
            "(resolution_status = 'resolved' AND resolved_entity_id IS NOT NULL "
            "AND detection_id IS NULL AND jsonb_array_length(identity_candidates) = 0) OR "
            "(resolution_status = 'ambiguous' AND resolved_entity_id IS NULL "
            "AND detection_id IS NOT NULL "
            "AND jsonb_array_length(identity_candidates) BETWEEN 2 AND 32)",
            name="ck_spatial_observation_evidence_identity_shape",
        ),
        sa.CheckConstraint(
            "x_m BETWEEN -1000000 AND 1000000 "
            "AND y_m BETWEEN -1000000 AND 1000000 "
            "AND z_m BETWEEN -1000000 AND 1000000",
            name="ck_spatial_observation_evidence_metric_bounds",
        ),
        sa.CheckConstraint(
            "qx BETWEEN -1 AND 1 AND qy BETWEEN -1 AND 1 "
            "AND qz BETWEEN -1 AND 1 AND qw BETWEEN -1 AND 1 "
            "AND qx * qx + qy * qy + qz * qz + qw * qw BETWEEN 0.999999 AND 1.000001",
            name="ck_spatial_observation_evidence_unit_quaternion",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_spatial_observation_evidence_confidence",
        ),
        sa.CheckConstraint(
            "claim_fingerprint ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$'",
            name="ck_spatial_observation_evidence_hashes",
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_model_id"], ["site_model_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_operation_run_id"], ["ontology_operation_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_spatial_observation_evidence_project_branch_id",
        "spatial_observation_evidence",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_spatial_observation_evidence_tenant_id",
        "spatial_observation_evidence",
        ["tenant_id"],
    )
    op.create_index(
        "ix_spatial_observation_evidence_time",
        "spatial_observation_evidence",
        ["site_model_id", "observed_at"],
    )
    op.create_index(
        "ix_spatial_observation_evidence_source_run",
        "spatial_observation_evidence",
        ["source_operation_run_id"],
    )
    op.create_index(
        "uq_spatial_observation_evidence_claim",
        "spatial_observation_evidence",
        ["site_model_id", "claim_fingerprint", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_table("spatial_observation_evidence")
