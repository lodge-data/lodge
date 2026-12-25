"""add append-only spatial transform reviews

Revision ID: 0576
Revises: 0575
Create Date: 2026-09-19 15:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0576"
down_revision = "0575"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "spatial_frame_transform_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("site_model_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("transform_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decision", sa.String(length=24), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reviewer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('accept','reject','request_revision')",
            name="ck_spatial_frame_transform_review_decision",
        ),
        sa.CheckConstraint(
            "length(trim(rationale)) > 0",
            name="ck_spatial_frame_transform_review_rationale",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(evidence) = 'array' AND jsonb_array_length(evidence) > 0",
            name="ck_spatial_frame_transform_review_evidence",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["site_model_id"], ["site_model_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["transform_id"], ["spatial_frame_transforms.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_spatial_frame_transform_review_latest",
        "spatial_frame_transform_reviews",
        ["transform_id", "decided_at", "id"],
    )
    op.create_index(
        "uq_spatial_frame_transform_review_request",
        "spatial_frame_transform_reviews",
        ["transform_id", "request_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    for column in ("tenant_id", "project_id", "project_branch_id", "site_model_id"):
        op.create_index(
            f"ix_spatial_frame_transform_reviews_{column}",
            "spatial_frame_transform_reviews",
            [column],
        )


def downgrade() -> None:
    op.drop_table("spatial_frame_transform_reviews")
