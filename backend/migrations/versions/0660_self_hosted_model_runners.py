"""Self-hosted model runners, video event models, and uploaded model bundles.

* ``model_compute_runners`` registers runner daemons by token digest (tenant
  row security installed like every other tenant table).
* Compute profiles and runs accept the ``self_hosted`` provider; runs gain the
  provider CHECK the profiles already had.
* Models accept the ``video_events`` task type, which has no target column.
* Versions accept ``uploaded_artifact`` bundles, which have no training run and
  no environment lock and are approved with a recorded note.

Every changed CHECK only widens the accepted values, so existing rows validate.
The tables are small, but a blocked ALTER queues every read behind it.

Revision ID: 0660
Revises: 0659
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0660"
down_revision = "0659"
branch_labels = None
depends_on = None

_RUNNERS = "model_compute_runners"


def _replace_check(name: str, table: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    _replace_check(
        "ck_model_compute_profiles_provider",
        "model_compute_profiles",
        "provider IN ('azure_ml_serverless','self_hosted')",
    )
    op.create_check_constraint(
        "ck_model_runs_provider",
        "model_runs",
        "provider IN ('azure_ml_serverless','self_hosted')",
    )
    _replace_check(
        "ck_model_assets_task_type",
        "model_assets",
        "task_type IN ('classification','regression','video_events')",
    )
    op.alter_column("model_assets", "target_column", nullable=True)
    op.create_check_constraint(
        "ck_model_assets_target_column",
        "model_assets",
        "task_type = 'video_events' OR target_column IS NOT NULL",
    )
    _replace_check(
        "ck_model_versions_source_kind",
        "model_versions",
        "source_kind IN ('training_run','managed_import','uploaded_artifact')",
    )
    _replace_check(
        "ck_model_versions_source_run",
        "model_versions",
        "(source_kind = 'training_run' AND training_run_id IS NOT NULL) OR "
        "(source_kind IN ('managed_import','uploaded_artifact') AND training_run_id IS NULL)",
    )
    op.alter_column("model_versions", "environment_lock_key", nullable=True)
    op.alter_column("model_versions", "environment_lock_sha256", nullable=True)
    op.create_check_constraint(
        "ck_model_versions_environment_lock",
        "model_versions",
        "source_kind = 'uploaded_artifact' OR "
        "(environment_lock_key IS NOT NULL AND environment_lock_sha256 IS NOT NULL)",
    )
    op.add_column("model_versions", sa.Column("approval_note", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_model_versions_artifact_approval",
        "model_versions",
        "source_kind <> 'uploaded_artifact' OR state <> 'approved' OR "
        "(approval_note IS NOT NULL AND approved_by IS NOT NULL AND approved_at IS NOT NULL)",
    )

    op.create_table(
        _RUNNERS,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("labels", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_version", sa.String(length=64), nullable=True),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_model_compute_runners_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "cardinality(labels) BETWEEN 1 AND 16",
            name="ck_model_compute_runners_labels",
        ),
        sa.CheckConstraint("char_length(token_hash) = 64", name="ck_model_compute_runners_hash"),
        sa.CheckConstraint(
            "(enabled AND disabled_at IS NULL) OR (NOT enabled AND disabled_at IS NOT NULL)",
            name="ck_model_compute_runners_disabled",
        ),
    )
    op.create_index(f"ix_{_RUNNERS}_tenant_id", _RUNNERS, ["tenant_id"])
    op.create_index(f"ix_{_RUNNERS}_created_by", _RUNNERS, ["created_by"])
    op.create_index("uq_model_compute_runners_token_hash", _RUNNERS, ["token_hash"], unique=True)
    for table in tenant_tables(op.get_bind()):
        if table.name == _RUNNERS:
            for statement in install_statements(table):
                op.execute(statement)


def _refuse_if_present(sql: str, what: str) -> None:
    if op.get_bind().execute(sa.text(sql)).scalar_one():
        raise RuntimeError(f"cannot downgrade while {what} exist")


def downgrade() -> None:
    _refuse_if_present(
        "SELECT count(*) FROM model_compute_profiles WHERE provider = 'self_hosted'",
        "self-hosted compute profiles",
    )
    _refuse_if_present(
        "SELECT count(*) FROM model_runs WHERE provider = 'self_hosted'", "self-hosted model runs"
    )
    _refuse_if_present(
        "SELECT count(*) FROM model_assets WHERE task_type = 'video_events'", "video event models"
    )
    _refuse_if_present(
        "SELECT count(*) FROM model_versions WHERE source_kind = 'uploaded_artifact'",
        "uploaded model versions",
    )
    op.drop_table(_RUNNERS)
    op.drop_constraint("ck_model_versions_artifact_approval", "model_versions", type_="check")
    op.drop_column("model_versions", "approval_note")
    op.drop_constraint("ck_model_versions_environment_lock", "model_versions", type_="check")
    op.alter_column("model_versions", "environment_lock_sha256", nullable=False)
    op.alter_column("model_versions", "environment_lock_key", nullable=False)
    _replace_check(
        "ck_model_versions_source_run",
        "model_versions",
        "(source_kind = 'training_run' AND training_run_id IS NOT NULL) OR "
        "(source_kind = 'managed_import' AND training_run_id IS NULL)",
    )
    _replace_check(
        "ck_model_versions_source_kind",
        "model_versions",
        "source_kind IN ('training_run','managed_import')",
    )
    op.drop_constraint("ck_model_assets_target_column", "model_assets", type_="check")
    op.alter_column("model_assets", "target_column", nullable=False)
    _replace_check(
        "ck_model_assets_task_type",
        "model_assets",
        "task_type IN ('classification','regression')",
    )
    op.drop_constraint("ck_model_runs_provider", "model_runs", type_="check")
    _replace_check(
        "ck_model_compute_profiles_provider",
        "model_compute_profiles",
        "provider IN ('azure_ml_serverless')",
    )
