"""Add scale-to-zero model serving and inference evidence.

Revision ID: 0480
Revises: 0479
Create Date: 2026-08-26 00:45:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0480"
down_revision = "0479"
branch_labels = None
depends_on = None


def _identity_columns() -> tuple[sa.Column, ...]:
    return (
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
    )


def upgrade() -> None:
    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email','function',"
        "'agent_task','model_inference','media_comparison',"
        "'observation_identity_correction','resource_task','route_planning')",
    )
    op.add_column(
        "model_compute_profiles",
        sa.Column(
            "runner_kind",
            sa.String(32),
            server_default="builtin_tabular",
            nullable=False,
        ),
    )
    op.add_column(
        "model_compute_profiles",
        sa.Column(
            "runner_module",
            sa.String(256),
            server_default="lodge_model_runner",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_model_compute_profiles_runner_kind",
        "model_compute_profiles",
        "runner_kind IN ('builtin_tabular','approved_custom')",
    )
    op.add_column(
        "model_versions",
        sa.Column(
            "runtime_kind",
            sa.String(32),
            server_default="builtin_tabular",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_model_versions_runtime_kind",
        "model_versions",
        "runtime_kind IN ('builtin_tabular','approved_custom')",
    )
    op.create_table(
        "model_serving_profiles",
        *_identity_columns(),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(256), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("region", sa.String(64), nullable=False),
        sa.Column("cpu_millicores", sa.Integer(), nullable=False),
        sa.Column("memory_mib", sa.Integer(), nullable=False),
        sa.Column("max_replicas", sa.Integer(), nullable=False),
        sa.Column("concurrent_requests", sa.Integer(), nullable=False),
        sa.Column("request_timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("max_request_rows", sa.Integer(), nullable=False),
        sa.Column("max_request_bytes", sa.Integer(), nullable=False),
        sa.Column("cpu_rate_microusd_per_second", sa.BigInteger(), nullable=False),
        sa.Column("memory_gib_rate_microusd_per_second", sa.BigInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint("cpu_millicores BETWEEN 250 AND 4000", name="ck_serving_profile_cpu"),
        sa.CheckConstraint("memory_mib BETWEEN 512 AND 8192", name="ck_serving_profile_memory"),
        sa.CheckConstraint("max_replicas BETWEEN 1 AND 100", name="ck_serving_profile_replicas"),
        sa.CheckConstraint(
            "concurrent_requests BETWEEN 1 AND 1000",
            name="ck_serving_profile_concurrency",
        ),
        sa.CheckConstraint(
            "request_timeout_seconds BETWEEN 1 AND 300",
            name="ck_serving_profile_timeout",
        ),
        sa.CheckConstraint(
            "max_request_rows BETWEEN 1 AND 100000", name="ck_serving_profile_rows"
        ),
        sa.CheckConstraint(
            "max_request_bytes BETWEEN 1024 AND 104857600",
            name="ck_serving_profile_bytes",
        ),
        sa.CheckConstraint(
            "cpu_rate_microusd_per_second >= 0 AND "
            "memory_gib_rate_microusd_per_second >= 0",
            name="ck_serving_profile_rates",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_model_serving_profiles_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_model_serving_profiles_tenant_id", "model_serving_profiles", ["tenant_id"]
    )

    op.create_table(
        "model_inference_policies",
        *_identity_columns(),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("monthly_budget_microusd", sa.BigInteger(), nullable=False),
        sa.Column("per_request_limit_microusd", sa.BigInteger(), nullable=False),
        sa.Column("max_active_deployments", sa.Integer(), nullable=False),
        sa.Column("max_concurrent_requests", sa.Integer(), nullable=False),
        sa.Column("max_requests_per_minute", sa.Integer(), nullable=False),
        sa.Column("max_requests_per_day", sa.Integer(), nullable=False),
        sa.Column("allowed_profile_ids", postgresql.JSONB(), nullable=False),
        sa.Column("allowed_regions", postgresql.JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint("monthly_budget_microusd >= 0", name="ck_inference_policy_budget"),
        sa.CheckConstraint("per_request_limit_microusd >= 0", name="ck_inference_policy_request"),
        sa.CheckConstraint(
            "max_active_deployments BETWEEN 1 AND 1000",
            name="ck_inference_policy_deployments",
        ),
        sa.CheckConstraint(
            "max_concurrent_requests BETWEEN 1 AND 10000",
            name="ck_inference_policy_concurrency",
        ),
        sa.CheckConstraint(
            "max_requests_per_minute BETWEEN 1 AND 1000000",
            name="ck_inference_policy_rpm",
        ),
        sa.CheckConstraint(
            "max_requests_per_day BETWEEN 1 AND 100000000",
            name="ck_inference_policy_daily",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            name="uq_model_inference_policies_scope",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_model_inference_policies_tenant_id", "model_inference_policies", ["tenant_id"]
    )
    op.create_index(
        "ix_model_inference_policies_project_id", "model_inference_policies", ["project_id"]
    )

    op.create_table(
        "model_deployments",
        *_identity_columns(),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("model_release_id", sa.Uuid(), nullable=False),
        sa.Column("serving_profile_id", sa.Uuid(), nullable=False),
        sa.Column("inference_policy_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(64), nullable=False),
        sa.Column("progress", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("provider_resource_id", sa.String(2048), nullable=True),
        sa.Column("provider_app_name", sa.String(64), nullable=False),
        sa.Column("provider_fqdn", sa.String(512), nullable=True),
        sa.Column("region", sa.String(64), nullable=False),
        sa.Column("min_replicas", sa.Integer(), nullable=False),
        sa.Column("max_replicas", sa.Integer(), nullable=False),
        sa.Column("serving_manifest_key", sa.String(1024), nullable=False),
        sa.Column("serving_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("accrued_cost_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column("cost_currency", sa.String(3), nullable=False),
        sa.Column("cost_reconciliation_status", sa.String(32), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provisioned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("terminal_error_code", sa.String(128), nullable=True),
        sa.Column("terminal_error_message", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued','provisioning','ready','stopping','stopped','failed')",
            name="ck_model_deployments_status",
        ),
        sa.CheckConstraint("min_replicas = 0", name="ck_model_deployments_scale_zero"),
        sa.CheckConstraint(
            "max_replicas BETWEEN 1 AND 100", name="ck_model_deployments_replicas"
        ),
        sa.CheckConstraint("accrued_cost_microusd >= 0", name="ck_model_deployments_accrued"),
        sa.CheckConstraint(
            "actual_cost_microusd IS NULL OR actual_cost_microusd >= 0",
            name="ck_model_deployments_actual",
        ),
        sa.ForeignKeyConstraint(["inference_policy_id"], ["model_inference_policies.id"]),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_release_id"], ["model_releases.id"]),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_versions.id"]),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["serving_profile_id"], ["model_serving_profiles.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_deployments_tenant_id", "model_deployments", ["tenant_id"])
    op.create_index("ix_model_deployments_project_id", "model_deployments", ["project_id"])
    op.create_index("ix_model_deployments_model_id", "model_deployments", ["model_id"])
    op.create_index("ix_model_deployments_status", "model_deployments", ["status"])
    op.create_index(
        "ix_model_deployments_cancel_requested_at",
        "model_deployments",
        ["cancel_requested_at"],
    )
    op.create_index(
        "ix_model_deployments_project_status",
        "model_deployments",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "uq_model_deployments_active_channel",
        "model_deployments",
        ["model_id", "channel", "project_branch_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued','provisioning','ready','stopping')"),
        postgresql_nulls_not_distinct=True,
    )

    op.create_table(
        "model_deployment_telemetry_samples",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("deployment_id", sa.Uuid(), nullable=False),
        sa.Column("provider_sample_id", sa.String(256), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_status", sa.String(64), nullable=False),
        sa.Column("billed_cost_microusd", sa.BigInteger(), nullable=True),
        sa.Column("metrics", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.CheckConstraint(
            "billed_cost_microusd IS NULL OR billed_cost_microusd >= 0",
            name="ck_model_deployment_telemetry_cost",
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["model_deployments.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_model_deployment_telemetry_samples_tenant_id",
        "model_deployment_telemetry_samples",
        ["tenant_id"],
    )
    op.create_index(
        "ix_model_deployment_telemetry_samples_project_branch_id",
        "model_deployment_telemetry_samples",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_model_deployment_telemetry_samples_deployment_id",
        "model_deployment_telemetry_samples",
        ["deployment_id"],
    )
    op.create_index(
        "ix_model_deployment_telemetry_time",
        "model_deployment_telemetry_samples",
        ["deployment_id", "observed_at"],
    )

    op.create_table(
        "model_inference_requests",
        *_identity_columns(),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("deployment_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("request_size_bytes", sa.Integer(), nullable=False),
        sa.Column("input_object_key", sa.String(1024), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("output_object_key", sa.String(1024), nullable=True),
        sa.Column("output_sha256", sa.String(64), nullable=True),
        sa.Column("output_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("provider_request_id", sa.String(256), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("model_inference_ms", sa.Float(), nullable=True),
        sa.Column("model_load_ms", sa.Float(), nullable=True),
        sa.Column("cold_start", sa.Boolean(), nullable=True),
        sa.Column("accrued_cost_microusd", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("terminal_error_code", sa.String(128), nullable=True),
        sa.Column("terminal_error_message", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('admitted','running','succeeded','failed')",
            name="ck_model_inference_requests_status",
        ),
        sa.CheckConstraint("row_count > 0", name="ck_model_inference_requests_rows"),
        sa.CheckConstraint(
            "request_size_bytes > 0", name="ck_model_inference_requests_size"
        ),
        sa.CheckConstraint(
            "accrued_cost_microusd >= 0", name="ck_model_inference_requests_cost"
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["deployment_id"], ["model_deployments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_versions.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "deployment_id",
            "idempotency_key",
            name="uq_model_inference_request_idempotency",
        ),
    )
    op.create_index(
        "ix_model_inference_requests_tenant_id", "model_inference_requests", ["tenant_id"]
    )
    op.create_index(
        "ix_model_inference_requests_project_branch_id",
        "model_inference_requests",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_model_inference_requests_deployment_id",
        "model_inference_requests",
        ["deployment_id"],
    )
    op.create_index(
        "ix_model_inference_requests_project_id", "model_inference_requests", ["project_id"]
    )
    op.create_index(
        "ix_model_inference_requests_model_id", "model_inference_requests", ["model_id"]
    )
    op.create_index(
        "ix_model_inference_requests_status", "model_inference_requests", ["status"]
    )
    op.create_index(
        "ix_model_inference_requests_completed_at",
        "model_inference_requests",
        ["completed_at"],
    )
    op.create_index(
        "ix_model_inference_requests_deployment_time",
        "model_inference_requests",
        ["deployment_id", "created_at"],
    )
    op.create_index(
        "ix_model_inference_requests_project_time",
        "model_inference_requests",
        ["project_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("model_inference_requests")
    op.drop_table("model_deployment_telemetry_samples")
    op.drop_table("model_deployments")
    op.drop_table("model_inference_policies")
    op.drop_table("model_serving_profiles")
    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email','function',"
        "'agent_task','media_comparison','observation_identity_correction',"
        "'resource_task','route_planning')",
    )
    op.drop_constraint(
        "ck_model_compute_profiles_runner_kind",
        "model_compute_profiles",
        type_="check",
    )
    op.drop_column("model_compute_profiles", "runner_module")
    op.drop_column("model_compute_profiles", "runner_kind")
    op.drop_constraint(
        "ck_model_versions_runtime_kind",
        "model_versions",
        type_="check",
    )
    op.drop_column("model_versions", "runtime_kind")
