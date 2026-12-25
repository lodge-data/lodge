"""Rules that fire operations when an operational object changes.

``occurrence_key`` is NOT NULL and carries the whole idempotency contract.
Keying a firing on (rule, entity, state_entered_at) would not work: Postgres
treats NULLs as distinct, so every trigger kind without a meaningful entry
timestamp would duplicate without limit.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0424"
down_revision = "0423"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "operational_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("trigger_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "trigger_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column("condition", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column(
            "effect_kind",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'propose_operation'"),
        ),
        sa.Column(
            "operation_type_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ontology_operation_type_definitions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parameter_bindings",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "timezone_name", sa.String(length=64), nullable=False, server_default=sa.text("'UTC'")
        ),
        sa.Column("last_fired_bucket", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_fire_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "trigger_kind IN ('state_entered','state_dwell','property_changed',"
            "'operation_outcome','schedule')",
            name="ck_operational_rule_trigger_kind",
        ),
        sa.CheckConstraint(
            "effect_kind IN ('propose_operation','execute_operation')",
            name="ck_operational_rule_effect_kind",
        ),
    )
    op.create_index("ix_operational_rules_project_id", "operational_rules", ["project_id"])
    op.create_index("ix_operational_rules_tenant_id", "operational_rules", ["tenant_id"])
    op.create_index("ix_operational_rules_entity_type", "operational_rules", ["entity_type"])
    op.create_index(
        "ix_operational_rules_operation_type_id", "operational_rules", ["operation_type_id"]
    )
    op.create_index("ix_operational_rules_next_fire_at", "operational_rules", ["next_fire_at"])
    op.create_index(
        "ix_operational_rules_dispatch",
        "operational_rules",
        ["tenant_id", "project_id", "trigger_kind", "enabled"],
    )
    op.create_index(
        "ix_operational_rules_branch",
        "operational_rules",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )

    op.create_table(
        "operational_rule_firings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "rule_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("operational_rules.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("occurrence_key", sa.String(length=512), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default=sa.text("'succeeded'")
        ),
        sa.Column("operation_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('succeeded','failed','skipped')",
            name="ck_operational_rule_firing_status",
        ),
    )
    op.create_index(
        "uq_operational_rule_firing",
        "operational_rule_firings",
        ["rule_id", "occurrence_key", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_operational_rule_firings_project_id", "operational_rule_firings", ["project_id"]
    )
    op.create_index(
        "ix_operational_rule_firings_tenant_id", "operational_rule_firings", ["tenant_id"]
    )
    op.create_index("ix_operational_rule_firings_rule_id", "operational_rule_firings", ["rule_id"])
    op.create_index(
        "ix_operational_rule_firings_entity_id", "operational_rule_firings", ["entity_id"]
    )
    op.create_index(
        "ix_operational_rule_firings_operation_run_id",
        "operational_rule_firings",
        ["operation_run_id"],
    )
    op.create_index(
        "ix_operational_rule_firings_rule", "operational_rule_firings", ["rule_id", "created_at"]
    )
    op.create_index(
        "ix_operational_rule_firings_entity",
        "operational_rule_firings",
        ["entity_id", "created_at"],
    )

    op.create_table(
        "operational_rule_dispatch_cursors",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("last_emitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("project_id", name="uq_operational_rule_cursor_project"),
    )
    op.create_index(
        "ix_operational_rule_dispatch_cursors_tenant_id",
        "operational_rule_dispatch_cursors",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_table("operational_rule_dispatch_cursors")
    op.drop_table("operational_rule_firings")
    op.drop_table("operational_rules")
