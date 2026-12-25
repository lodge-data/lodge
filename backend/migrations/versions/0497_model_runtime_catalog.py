"""Add governed model runtime defaults and serving hardware rates.

Revision ID: 0497
Revises: 0496
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0497"
down_revision: Union[str, None] = "0496"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_serving_profile_rates", "model_serving_profiles", type_="check")
    op.add_column("model_serving_profiles", sa.Column("accelerator_name", sa.String(128)))
    op.add_column(
        "model_serving_profiles",
        sa.Column("accelerator_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "model_serving_profiles",
        sa.Column("accelerator_memory_mib", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "model_serving_profiles",
        sa.Column(
            "gpu_rate_microusd_per_second", sa.BigInteger(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "model_serving_profiles",
        sa.Column("rate_source", sa.String(64), nullable=False, server_default="configured"),
    )
    op.add_column(
        "model_serving_profiles",
        sa.Column("rate_updated_at", sa.DateTime(timezone=True)),
    )
    op.create_check_constraint(
        "ck_serving_profile_rates",
        "model_serving_profiles",
        "cpu_rate_microusd_per_second >= 0 AND "
        "memory_gib_rate_microusd_per_second >= 0 AND "
        "gpu_rate_microusd_per_second >= 0",
    )
    op.execute(
        sa.text(
            """
            UPDATE model_serving_profiles
            SET cpu_rate_microusd_per_second = 24,
                memory_gib_rate_microusd_per_second = 3,
                rate_source = 'azure_public_payg_estimate',
                rate_updated_at = now(),
                accelerator_name = CASE
                    WHEN runtime_kind = 'lodge_m3_resolver' THEN 'NVIDIA T4'
                    ELSE accelerator_name
                END,
                accelerator_count = CASE
                    WHEN runtime_kind = 'lodge_m3_resolver' THEN 1
                    ELSE accelerator_count
                END,
                accelerator_memory_mib = CASE
                    WHEN runtime_kind = 'lodge_m3_resolver' THEN 16384
                    ELSE accelerator_memory_mib
                END,
                gpu_rate_microusd_per_second = CASE
                    WHEN runtime_kind = 'lodge_m3_resolver' THEN 639
                    ELSE gpu_rate_microusd_per_second
                END
            """
        )
    )
    op.create_table(
        "model_runtime_preferences",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid()),
        sa.Column("project_id", sa.Uuid()),
        sa.Column("model_id", sa.Uuid()),
        sa.Column("compute_profile_id", sa.Uuid()),
        sa.Column("serving_profile_id", sa.Uuid()),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint(
            "model_id IS NULL OR project_id IS NOT NULL",
            name="ck_model_runtime_preferences_model_scope",
        ),
        sa.CheckConstraint(
            "compute_profile_id IS NOT NULL OR serving_profile_id IS NOT NULL",
            name="ck_model_runtime_preferences_has_default",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["compute_profile_id"], ["model_compute_profiles.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["serving_profile_id"], ["model_serving_profiles.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "tenant_id",
        "project_id",
        "model_id",
        "compute_profile_id",
        "serving_profile_id",
    ):
        op.create_index(
            f"ix_model_runtime_preferences_{column}", "model_runtime_preferences", [column]
        )
    op.create_index(
        "uq_model_runtime_preferences_scope",
        "model_runtime_preferences",
        ["tenant_id", "project_id", "model_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.execute(
        sa.text(
            """
            INSERT INTO model_runtime_preferences (
                id,
                created_at,
                updated_at,
                tenant_id,
                project_id,
                model_id,
                compute_profile_id,
                serving_profile_id,
                updated_by,
                enabled
            )
            SELECT
                gen_random_uuid(),
                now(),
                now(),
                model.tenant_id,
                model.project_id,
                model.id,
                NULL,
                profile.id,
                model.updated_by,
                true
            FROM model_assets AS model
            JOIN model_serving_profiles AS profile
              ON profile.tenant_id IS NOT DISTINCT FROM model.tenant_id
             AND profile.enabled = true
             AND profile.runtime_kind = CASE
                 WHEN model.release_policy -> 'resolution_scorer' ->> 'enabled' = 'true'
                     THEN 'lodge_m3_resolver'
                 WHEN model.release_policy -> 'entity_encoder' ->> 'enabled' = 'true'
                     THEN 'lodge_m2_encoder'
                 ELSE NULL
             END
            WHERE model.archived_at IS NULL
              AND model.project_branch_id IS NULL
              AND model.training_spec ->> 'kind' = 'lodge_managed_import'
            """
        )
    )


def downgrade() -> None:
    op.drop_table("model_runtime_preferences")
    op.drop_constraint("ck_serving_profile_rates", "model_serving_profiles", type_="check")
    for column in (
        "rate_updated_at",
        "rate_source",
        "gpu_rate_microusd_per_second",
        "accelerator_memory_mib",
        "accelerator_count",
        "accelerator_name",
    ):
        op.drop_column("model_serving_profiles", column)
    op.create_check_constraint(
        "ck_serving_profile_rates",
        "model_serving_profiles",
        "cpu_rate_microusd_per_second >= 0 AND memory_gib_rate_microusd_per_second >= 0",
    )
