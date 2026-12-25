"""Add governed customer model lifecycle and compute controls.

Revision ID: 0479
Revises: 0478
Create Date: 2026-08-25 23:15:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0479"
down_revision = "0478"
branch_labels = None
depends_on = None


def _identity_columns() -> tuple[sa.Column, ...]:
    return (
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
    )


def _recreate_node_type_check(*, include_model_predict: bool) -> None:
    node_types = [
        "connector_sync",
        "datatable_materialization",
        "transform_run",
        "function_run",
        "ontology_query",
        "agent_run",
        "stream_analytics",
        "geocode",
        "web_enrich",
        "quality_check",
        "notification",
        "external_webhook",
    ]
    if include_model_predict:
        node_types.insert(5, "model_predict")
    allowed = ",".join(f"'{node_type}'" for node_type in node_types)
    op.execute(
        "ALTER TABLE managed_pipeline_nodes "
        "ADD CONSTRAINT ck_managed_pipeline_node_type "
        f"CHECK (node_type IN ({allowed})) NOT VALID"
    )


def upgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    _recreate_node_type_check(include_model_predict=True)
    op.create_table(
        "model_compute_profiles",
        *_identity_columns(),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(256), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("region", sa.String(64), nullable=False),
        sa.Column("instance_type", sa.String(128), nullable=False),
        sa.Column("quota_name", sa.String(256), nullable=False),
        sa.Column("cores_per_instance", sa.Integer(), nullable=False),
        sa.Column("tier", sa.String(16), nullable=False),
        sa.Column("gpu_count_per_instance", sa.Integer(), nullable=False),
        sa.Column("max_instances", sa.Integer(), nullable=False),
        sa.Column("max_runtime_seconds", sa.Integer(), nullable=False),
        sa.Column("hourly_rate_microusd", sa.BigInteger(), nullable=False),
        sa.Column("environment_id", sa.String(2048), nullable=False),
        sa.Column("code_id", sa.String(2048), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "provider IN ('azure_ml_serverless')",
            name="ck_model_compute_profiles_provider",
        ),
        sa.CheckConstraint("tier IN ('standard','spot')", name="ck_model_compute_profiles_tier"),
        sa.CheckConstraint(
            "max_instances BETWEEN 1 AND 64", name="ck_model_compute_profiles_instances"
        ),
        sa.CheckConstraint(
            "max_runtime_seconds BETWEEN 60 AND 604800",
            name="ck_model_compute_profiles_runtime",
        ),
        sa.CheckConstraint(
            "hourly_rate_microusd > 0", name="ck_model_compute_profiles_hourly_rate"
        ),
        sa.CheckConstraint(
            "cores_per_instance BETWEEN 1 AND 1024",
            name="ck_model_compute_profiles_cores",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_model_compute_profiles_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_model_compute_profiles_tenant_id", "model_compute_profiles", ["tenant_id"])

    op.create_table(
        "model_compute_policies",
        *_identity_columns(),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("monthly_budget_microusd", sa.BigInteger(), nullable=False),
        sa.Column("per_run_limit_microusd", sa.BigInteger(), nullable=False),
        sa.Column("max_concurrent_runs", sa.Integer(), nullable=False),
        sa.Column("max_concurrent_gpu_runs", sa.Integer(), nullable=False),
        sa.Column("allowed_profile_ids", postgresql.JSONB(), nullable=False),
        sa.Column("allowed_regions", postgresql.JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint("monthly_budget_microusd >= 0", name="ck_model_compute_policy_budget"),
        sa.CheckConstraint("per_run_limit_microusd >= 0", name="ck_model_compute_policy_run_limit"),
        sa.CheckConstraint(
            "max_concurrent_runs BETWEEN 1 AND 1024",
            name="ck_model_compute_policy_concurrency",
        ),
        sa.CheckConstraint(
            "max_concurrent_gpu_runs BETWEEN 0 AND max_concurrent_runs",
            name="ck_model_compute_policy_gpu_concurrency",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            name="uq_model_compute_policies_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_model_compute_policies_tenant_id", "model_compute_policies", ["tenant_id"])
    op.create_index(
        "ix_model_compute_policies_project_id", "model_compute_policies", ["project_id"]
    )

    op.create_table(
        "model_assets",
        *_identity_columns(),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("task_type", sa.String(32), nullable=False),
        sa.Column("target_column", sa.String(256), nullable=False),
        sa.Column("entity_key_column", sa.String(256), nullable=True),
        sa.Column("event_time_column", sa.String(256), nullable=True),
        sa.Column("input_schema", postgresql.JSONB(), nullable=False),
        sa.Column("output_schema", postgresql.JSONB(), nullable=False),
        sa.Column("training_spec", postgresql.JSONB(), nullable=False),
        sa.Column("release_policy", postgresql.JSONB(), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "task_type IN ('classification','regression')", name="ck_model_assets_task_type"
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_assets_tenant_id", "model_assets", ["tenant_id"])
    op.create_index("ix_model_assets_project_id", "model_assets", ["project_id"])
    op.create_index("ix_model_assets_project_branch_id", "model_assets", ["project_branch_id"])
    op.create_index("ix_model_assets_archived_at", "model_assets", ["archived_at"])
    op.create_index("ix_model_assets_created_by", "model_assets", ["created_by"])
    op.create_index("ix_model_assets_updated_by", "model_assets", ["updated_by"])
    op.create_index("ix_model_assets_project", "model_assets", ["tenant_id", "project_id"])
    op.create_index(
        "uq_model_assets_project_name_active",
        "model_assets",
        ["project_id", "name", "project_branch_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )

    op.create_table(
        "model_runs",
        *_identity_columns(),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("run_kind", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(64), nullable=False),
        sa.Column("progress", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("compute_profile_id", sa.Uuid(), nullable=False),
        sa.Column("requested_instances", sa.Integer(), nullable=False),
        sa.Column("max_runtime_seconds", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("provider_job_id", sa.String(256), nullable=True),
        sa.Column("provider_state", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("input_bindings", postgresql.JSONB(), nullable=False),
        sa.Column("run_spec", postgresql.JSONB(), nullable=False),
        sa.Column("input_manifest_key", sa.String(1024), nullable=False),
        sa.Column("input_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("output_prefix", sa.String(1024), nullable=False),
        sa.Column("source_model_version_id", sa.Uuid(), nullable=True),
        sa.Column("output_model_version_id", sa.Uuid(), nullable=True),
        sa.Column("output_datatable_id", sa.Uuid(), nullable=True),
        sa.Column("reserved_cost_microusd", sa.BigInteger(), nullable=False),
        sa.Column("accrued_cost_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column("cost_currency", sa.String(3), nullable=False),
        sa.Column("cost_reconciliation_status", sa.String(32), nullable=False),
        sa.Column("cost_reconciliation_attempts", sa.Integer(), nullable=False),
        sa.Column("cost_reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("admitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("terminal_error_code", sa.String(128), nullable=True),
        sa.Column("terminal_error_message", sa.Text(), nullable=True),
        sa.Column("result_manifest_key", sa.String(1024), nullable=True),
        sa.Column("result_manifest_sha256", sa.String(64), nullable=True),
        sa.CheckConstraint(
            "run_kind IN ('train','evaluate','batch_predict')", name="ck_model_runs_kind"
        ),
        sa.CheckConstraint(
            "status IN ('queued','provisioning','running','cancelling',"
            "'succeeded','failed','cancelled')",
            name="ck_model_runs_status",
        ),
        sa.CheckConstraint("requested_instances BETWEEN 1 AND 64", name="ck_model_runs_instances"),
        sa.CheckConstraint(
            "max_runtime_seconds BETWEEN 60 AND 604800", name="ck_model_runs_runtime"
        ),
        sa.CheckConstraint("reserved_cost_microusd >= 0", name="ck_model_runs_reserved_cost"),
        sa.CheckConstraint(
            "actual_cost_microusd IS NULL OR actual_cost_microusd >= 0",
            name="ck_model_runs_actual_cost",
        ),
        sa.CheckConstraint("accrued_cost_microusd >= 0", name="ck_model_runs_accrued_cost"),
        sa.CheckConstraint(
            "cost_reconciliation_status IN "
            "('reserved','pending','reconciled','not_incurred','unattributed','error')",
            name="ck_model_runs_cost_reconciliation",
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["compute_profile_id"], ["model_compute_profiles.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["output_datatable_id"], ["data_tables.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in (
        "tenant_id",
        "project_branch_id",
        "model_id",
        "project_id",
        "status",
        "compute_profile_id",
        "output_model_version_id",
        "output_datatable_id",
        "requested_by",
        "cancel_requested_at",
    ):
        op.create_index(f"ix_model_runs_{column}", "model_runs", [column])
    op.create_index("ix_model_runs_model_created", "model_runs", ["model_id", "created_at"])
    op.create_index("ix_model_runs_active", "model_runs", ["tenant_id", "project_id", "status"])
    op.create_index("ix_model_runs_provider_job", "model_runs", ["provider", "provider_job_id"])

    op.create_table(
        "model_versions",
        *_identity_columns(),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("training_run_id", sa.Uuid(), nullable=False),
        sa.Column("artifact_key", sa.String(1024), nullable=False),
        sa.Column("artifact_sha256", sa.String(64), nullable=False),
        sa.Column("artifact_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("manifest_key", sa.String(1024), nullable=False),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("environment_lock_key", sa.String(1024), nullable=False),
        sa.Column("environment_lock_sha256", sa.String(64), nullable=False),
        sa.Column("input_schema", postgresql.JSONB(), nullable=False),
        sa.Column("output_schema", postgresql.JSONB(), nullable=False),
        sa.Column("metrics_summary", postgresql.JSONB(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approval_evaluation_run_id", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('candidate','approved','retired')", name="ck_model_versions_state"
        ),
        sa.CheckConstraint("artifact_size_bytes >= 0", name="ck_model_versions_artifact_size"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["training_run_id"], ["model_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["approval_evaluation_run_id"], ["model_runs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("training_run_id"),
        sa.UniqueConstraint(
            "model_id",
            "version",
            "project_branch_id",
            name="uq_model_versions_number",
            postgresql_nulls_not_distinct=True,
        ),
    )
    for column in (
        "tenant_id",
        "project_branch_id",
        "model_id",
        "project_id",
        "artifact_sha256",
    ):
        op.create_index(f"ix_model_versions_{column}", "model_versions", [column])
    op.create_index(
        "ix_model_versions_model_state",
        "model_versions",
        ["model_id", "state", "created_at"],
    )
    op.create_foreign_key(
        "fk_model_runs_source_model_version_id",
        "model_runs",
        "model_versions",
        ["source_model_version_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_model_runs_output_model_version_id",
        "model_runs",
        "model_versions",
        ["output_model_version_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "model_releases",
        *_identity_columns(),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(64), nullable=False),
        sa.Column("released_by", sa.Uuid(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["released_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_releases_tenant_id", "model_releases", ["tenant_id"])
    op.create_index("ix_model_releases_project_branch_id", "model_releases", ["project_branch_id"])
    op.create_index("ix_model_releases_model_id", "model_releases", ["model_id"])
    op.create_index(
        "uq_model_releases_active_channel",
        "model_releases",
        ["model_id", "channel", "project_branch_id"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_model_releases_version", "model_releases", ["model_version_id", "released_at"]
    )

    op.create_table(
        "model_run_telemetry_samples",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("provider_sample_id", sa.String(256), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_status", sa.String(64), nullable=False),
        sa.Column("instance_count", sa.Integer(), nullable=False),
        sa.Column("cpu_seconds", sa.Float(), nullable=False),
        sa.Column("memory_gib_seconds", sa.Float(), nullable=False),
        sa.Column("gpu_seconds", sa.Float(), nullable=False),
        sa.Column("billed_cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column("metrics", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.CheckConstraint("instance_count >= 0", name="ck_model_telemetry_instances"),
        sa.CheckConstraint("cpu_seconds >= 0", name="ck_model_telemetry_cpu"),
        sa.CheckConstraint("memory_gib_seconds >= 0", name="ck_model_telemetry_memory"),
        sa.CheckConstraint("gpu_seconds >= 0", name="ck_model_telemetry_gpu"),
        sa.CheckConstraint(
            "billed_cost_microusd IS NULL OR billed_cost_microusd >= 0",
            name="ck_model_telemetry_cost",
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["model_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "provider_sample_id", name="uq_model_run_telemetry_provider"),
    )
    op.create_index(
        "ix_model_run_telemetry_samples_tenant_id",
        "model_run_telemetry_samples",
        ["tenant_id"],
    )
    op.create_index(
        "ix_model_run_telemetry_samples_project_branch_id",
        "model_run_telemetry_samples",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_model_run_telemetry_samples_run_id", "model_run_telemetry_samples", ["run_id"]
    )
    op.create_index(
        "ix_model_run_telemetry_time",
        "model_run_telemetry_samples",
        ["run_id", "observed_at"],
    )


def downgrade() -> None:
    op.drop_table("model_run_telemetry_samples")
    op.drop_table("model_releases")
    op.drop_constraint("fk_model_runs_output_model_version_id", "model_runs", type_="foreignkey")
    op.drop_constraint("fk_model_runs_source_model_version_id", "model_runs", type_="foreignkey")
    op.drop_table("model_versions")
    op.drop_table("model_runs")
    op.drop_table("model_assets")
    op.drop_table("model_compute_policies")
    op.drop_table("model_compute_profiles")
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    _recreate_node_type_check(include_model_predict=False)
