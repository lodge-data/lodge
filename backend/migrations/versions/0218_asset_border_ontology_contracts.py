"""asset-border ontology contracts

Revision ID: 0218
Revises: 0217
Create Date: 2026-05-22 18:15:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0218"
down_revision = "0217"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_resolution_policies",
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("source_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("source_asset_id", sa.Uuid(), nullable=True),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="deterministic"),
        sa.Column(
            "rule_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("auto_accept", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("confidence_threshold", sa.Float(), nullable=False, server_default="0.92"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "mode IN ('deterministic','llm','hybrid')",
            name="ck_entity_resolution_policy_mode",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
            "entity_type_name",
            name="uq_entity_resolution_policy_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_entity_resolution_policies_entity_type",
        "entity_resolution_policies",
        ["tenant_id", "entity_type_name", "enabled"],
    )
    op.create_index(
        "ix_entity_resolution_policies_scope",
        "entity_resolution_policies",
        ["tenant_id", "project_id", "source_asset_kind", "source_asset_id"],
    )
    op.create_index(
        op.f("ix_entity_resolution_policies_tenant_id"),
        "entity_resolution_policies",
        ["tenant_id"],
    )

    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        "node_type IN ("
        "'connector_sync','datatable_materialization','transform_run',"
        "'quality_check','notification','external_webhook','analysis_output'"
        ")",
    )

    op.drop_constraint(
        "ck_managed_pipeline_run_status",
        "managed_pipeline_runs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_run_status",
        "managed_pipeline_runs",
        "status IN ('pending','running','succeeded','failed','blocked','cancelled','skipped')",
    )
    op.drop_constraint(
        "ck_managed_pipeline_run_node_status",
        "managed_pipeline_run_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_run_node_status",
        "managed_pipeline_run_nodes",
        "status IN ('pending','running','succeeded','failed','blocked','cancelled','skipped')",
    )
    op.drop_constraint(
        "ck_managed_pipeline_backfill_status",
        "managed_pipeline_backfills",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_backfill_status",
        "managed_pipeline_backfills",
        "status IN ('requested','running','succeeded','failed','blocked','cancelled')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_backfill_status",
        "managed_pipeline_backfills",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_backfill_status",
        "managed_pipeline_backfills",
        "status IN ('requested','running','succeeded','failed','cancelled')",
    )

    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        "node_type IN ("
        "'connector_sync','datatable_materialization','transform_run',"
        "'quality_check','notification','external_webhook','analysis_output'"
        ")",
    )

    op.drop_constraint(
        "ck_managed_pipeline_run_node_status",
        "managed_pipeline_run_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_run_node_status",
        "managed_pipeline_run_nodes",
        "status IN ('pending','running','succeeded','failed','cancelled','skipped')",
    )
    op.drop_constraint(
        "ck_managed_pipeline_run_status",
        "managed_pipeline_runs",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_run_status",
        "managed_pipeline_runs",
        "status IN ('pending','running','succeeded','failed','cancelled','skipped')",
    )

    op.drop_index(
        op.f("ix_entity_resolution_policies_tenant_id"),
        table_name="entity_resolution_policies",
    )
    op.drop_index(
        "ix_entity_resolution_policies_scope",
        table_name="entity_resolution_policies",
    )
    op.drop_index(
        "ix_entity_resolution_policies_entity_type",
        table_name="entity_resolution_policies",
    )
    op.drop_table("entity_resolution_policies")
