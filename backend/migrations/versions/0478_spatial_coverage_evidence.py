"""Retain append-only sensor-ray coverage evidence.

Revision ID: 0478
Revises: 0477
Create Date: 2026-08-25 22:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0478"
down_revision: Union[str, None] = "0477"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "spatial_coverage_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("site_model_id", sa.Uuid(), nullable=False),
        sa.Column("source_operation_run_id", sa.Uuid(), nullable=False),
        sa.Column("frame_entity_id", sa.Uuid(), nullable=False),
        sa.Column("observer_entity_id", sa.Uuid(), nullable=False),
        sa.Column("origin_x_m", sa.Float(), nullable=False),
        sa.Column("origin_y_m", sa.Float(), nullable=False),
        sa.Column("origin_z_m", sa.Float(), nullable=False),
        sa.Column("endpoint_x_m", sa.Float(), nullable=False),
        sa.Column("endpoint_y_m", sa.Float(), nullable=False),
        sa.Column("endpoint_z_m", sa.Float(), nullable=False),
        sa.Column("terminal_kind", sa.String(length=16), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("claim_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "terminal_kind IN ('clear','occupied')",
            name="ck_spatial_coverage_evidence_terminal_kind",
        ),
        sa.CheckConstraint(
            "origin_x_m BETWEEN -1000000 AND 1000000 "
            "AND origin_y_m BETWEEN -1000000 AND 1000000 "
            "AND origin_z_m BETWEEN -1000000 AND 1000000 "
            "AND endpoint_x_m BETWEEN -1000000 AND 1000000 "
            "AND endpoint_y_m BETWEEN -1000000 AND 1000000 "
            "AND endpoint_z_m BETWEEN -1000000 AND 1000000",
            name="ck_spatial_coverage_evidence_metric_bounds",
        ),
        sa.CheckConstraint(
            "NOT (origin_x_m = endpoint_x_m AND origin_y_m = endpoint_y_m "
            "AND origin_z_m = endpoint_z_m)",
            name="ck_spatial_coverage_evidence_nonzero_ray",
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_spatial_coverage_evidence_confidence",
        ),
        sa.CheckConstraint(
            "claim_fingerprint ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$'",
            name="ck_spatial_coverage_evidence_hashes",
        ),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["site_model_id"], ["site_model_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["source_operation_run_id"],
            ["ontology_operation_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_spatial_coverage_evidence_source_run",
        "spatial_coverage_evidence",
        ["source_operation_run_id"],
    )
    op.create_index(
        "ix_spatial_coverage_evidence_time",
        "spatial_coverage_evidence",
        ["site_model_id", "observed_at", "id"],
    )
    op.create_index(
        "uq_spatial_coverage_evidence_claim",
        "spatial_coverage_evidence",
        ["site_model_id", "claim_fingerprint", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_spatial_coverage_evidence_claim", table_name="spatial_coverage_evidence"
    )
    op.drop_index(
        "ix_spatial_coverage_evidence_time", table_name="spatial_coverage_evidence"
    )
    op.drop_index(
        "ix_spatial_coverage_evidence_source_run",
        table_name="spatial_coverage_evidence",
    )
    op.drop_table("spatial_coverage_evidence")
