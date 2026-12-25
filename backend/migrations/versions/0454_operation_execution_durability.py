"""Add durable worker execution records for ontology operations."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0454"
down_revision: Union[str, None] = "0453"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_ACTIVE = "status IN ('queued', 'running', 'stalled')"


def upgrade() -> None:
    op.create_table(
        "ontology_operation_executions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("work_units_done", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("work_units_total", sa.BigInteger(), nullable=True),
        sa.Column("failure_kind", sa.String(length=32), nullable=True),
        sa.Column("blocked_reason", sa.String(length=200), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("adapter", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=128), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remote_task_id", sa.String(length=255), nullable=True),
        sa.Column("attempt_limit", sa.Integer(), server_default="3", nullable=False),
        sa.Column(
            "checkpoint",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued','running','stalled','succeeded','failed','cancelled')",
            name="ck_ontology_operation_execution_status",
        ),
        sa.CheckConstraint(
            "attempt_limit > 0",
            name="ck_ontology_operation_execution_attempt_limit",
        ),
        sa.ForeignKeyConstraint(
            ["operation_run_id"],
            ["ontology_operation_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"],
            ["project_branches.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_ontology_operation_execution_run",
        "ontology_operation_executions",
        ["operation_run_id"],
        unique=True,
    )
    op.create_index(
        "ix_ontology_operation_execution_project_status",
        "ontology_operation_executions",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "ix_ontology_operation_execution_branch",
        "ontology_operation_executions",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_operation_executions_tenant_id",
        "ontology_operation_executions",
        ["tenant_id"],
    )
    op.create_index(
        "ix_ontology_operation_executions_project_id",
        "ontology_operation_executions",
        ["project_id"],
    )
    op.create_index(
        "ix_ontology_operation_executions_run_lease_active",
        "ontology_operation_executions",
        ["lease_expires_at"],
        postgresql_where=sa.text(_ACTIVE),
    )
    op.create_index(
        "ix_ontology_operation_executions_run_dispatch_active",
        "ontology_operation_executions",
        ["dispatch_expires_at"],
        postgresql_where=sa.text("status IN ('queued')"),
    )
    op.execute(
        """
        UPDATE ontology_operation_type_definitions AS operation_type
        SET adapter_config = (
            operation_type.adapter_config
            - 'resource_entity_ids'
            - 'alternative_resource_entity_ids'
        ) || jsonb_build_object(
            'roles',
            jsonb_build_array(
                jsonb_build_object(
                    'name', 'resource',
                    'entity_refs', COALESCE(
                        (
                            SELECT jsonb_agg(to_jsonb('entity:' || resource_id))
                            FROM jsonb_array_elements_text(
                                operation_type.adapter_config->'resource_entity_ids'
                            ) AS resource_id
                        ),
                        '[]'::jsonb
                    ),
                    'required_states', '[]'::jsonb,
                    'alternative_entity_refs', COALESCE(
                        (
                            SELECT jsonb_agg(to_jsonb('entity:' || resource_id))
                            FROM jsonb_array_elements_text(
                                operation_type.adapter_config->'alternative_resource_entity_ids'
                            ) AS resource_id
                        ),
                        '[]'::jsonb
                    )
                )
            )
        )
        WHERE execution_adapter = 'resource_task'
          AND NOT (adapter_config ? 'roles')
          AND jsonb_typeof(adapter_config->'resource_entity_ids') = 'array'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE ontology_operation_type_definitions AS operation_type
        SET adapter_config = (
            operation_type.adapter_config - 'roles'
        ) || jsonb_build_object(
            'resource_entity_ids', COALESCE(
                (
                    SELECT jsonb_agg(to_jsonb(substr(entity_ref, 8)))
                    FROM jsonb_array_elements_text(
                        operation_type.adapter_config->'roles'->0->'entity_refs'
                    ) AS entity_ref
                    WHERE entity_ref LIKE 'entity:%'
                ),
                '[]'::jsonb
            ),
            'alternative_resource_entity_ids', COALESCE(
                (
                    SELECT jsonb_agg(to_jsonb(substr(entity_ref, 8)))
                    FROM jsonb_array_elements_text(
                        operation_type.adapter_config->'roles'->0->'alternative_entity_refs'
                    ) AS entity_ref
                    WHERE entity_ref LIKE 'entity:%'
                ),
                '[]'::jsonb
            )
        )
        WHERE execution_adapter = 'resource_task'
          AND jsonb_typeof(adapter_config->'roles') = 'array'
          AND jsonb_array_length(adapter_config->'roles') = 1
          AND adapter_config->'roles'->0->>'name' = 'resource'
        """
    )
    op.drop_table("ontology_operation_executions")
