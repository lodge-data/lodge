"""Preserve competing spatial observation claims with source provenance."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0459"
down_revision: Union[str, None] = "0458"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "spatial_frame_transforms",
        sa.Column("source_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "spatial_frame_transforms",
        sa.Column("claim_fingerprint", sa.String(length=64), nullable=True),
    )
    op.execute(
        sa.text(
            """
            UPDATE spatial_frame_transforms
            SET claim_fingerprint =
                replace(id::text, '-', '') || replace(id::text, '-', '')
            WHERE observed_at IS NOT NULL
            """
        )
    )
    op.drop_index(
        "uq_spatial_frame_transform_observation",
        table_name="spatial_frame_transforms",
    )
    op.create_check_constraint(
        "ck_spatial_frame_transform_claim_fingerprint",
        "spatial_frame_transforms",
        "(observed_at IS NULL AND claim_fingerprint IS NULL) OR "
        "(observed_at IS NOT NULL AND claim_fingerprint ~ '^[0-9a-f]{64}$')",
    )
    op.create_index(
        "uq_spatial_frame_transform_observation",
        "spatial_frame_transforms",
        ["site_model_id", "child_entity_id", "claim_fingerprint", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("observed_at IS NOT NULL"),
    )
    op.create_index(
        "uq_spatial_frame_transform_static",
        "spatial_frame_transforms",
        ["site_model_id", "child_entity_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("observed_at IS NULL"),
    )


def downgrade() -> None:
    conflict = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT 1
            FROM spatial_frame_transforms
            WHERE observed_at IS NOT NULL
            GROUP BY site_model_id, child_entity_id, observed_at, project_branch_id
            HAVING count(*) > 1
            LIMIT 1
            """
            )
        )
        .first()
    )
    if conflict is not None:
        raise RuntimeError("Cannot downgrade while competing same-time spatial claims exist")
    op.drop_index(
        "uq_spatial_frame_transform_static",
        table_name="spatial_frame_transforms",
    )
    op.drop_index(
        "uq_spatial_frame_transform_observation",
        table_name="spatial_frame_transforms",
    )
    op.drop_constraint(
        "ck_spatial_frame_transform_claim_fingerprint",
        "spatial_frame_transforms",
        type_="check",
    )
    op.drop_column("spatial_frame_transforms", "claim_fingerprint")
    op.drop_column("spatial_frame_transforms", "source_locator")
    op.create_index(
        "uq_spatial_frame_transform_observation",
        "spatial_frame_transforms",
        ["site_model_id", "child_entity_id", "observed_at", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
