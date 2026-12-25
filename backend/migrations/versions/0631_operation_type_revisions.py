"""Record every version of an operation type's policy, and which one each run used.

Operation types were edited in place and a run kept only ``operation_type_id``,
so after an edit to approver roles, gates or effects nothing showed which rule
an earlier approval or execution ran under. Function source is edited in place
too, with no digest.

This revision:

1. creates ``ontology_operation_type_revisions``, append-only: a BEFORE UPDATE
   trigger refuses any change except the ownership labels (``tenant_id``,
   ``project_branch_id``);
2. backfills revision 1 for every existing operation type, archived ones
   included, from its current row. The digest is computed by Postgres over the
   definition's canonical ``jsonb`` text, as the application computes it;
3. adds ``operation_type_revision_id``, ``executed_operation_type_revision_id``
   and ``function_source_sha256`` to ``ontology_operation_runs``. Existing runs
   keep NULL: which policy they ran under was never recorded, and revision 1
   describes the type as it is now, not as it was then.

The run-table changes are short idempotent steps (``execute_with_lock_retries``):
constraints are added NOT VALID and validated separately, and the indexes are
built concurrently. The downgrade drops the columns, the table and the
trigger function.

Revision ID: 0631
Revises: 0630
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.migrations.lock_retry import execute_with_lock_retries
from backend.models.knowledge.ontology_operation_type_revisions import (
    DEFINITION_SHA256_SQL,
    OPERATION_TYPE_REVISION_IMMUTABLE_FUNCTION_SQL,
    OPERATION_TYPE_REVISION_IMMUTABLE_TRIGGER_SQL,
)

revision = "0631"
down_revision = "0630"
branch_labels = None
depends_on = None

_TABLE = "ontology_operation_type_revisions"
_RUNS = "ontology_operation_runs"

#: ``backend.modules.ontology.operations.type_revisions.POLICY_FIELDS``, spelled
#: out so this revision keeps meaning what it meant when it ran.
_DEFINITION_SQL = (
    "jsonb_build_object("
    "'name', t.name, "
    "'target_entity_type', t.target_entity_type, "
    "'allowed_source_states', t.allowed_source_states, "
    "'resulting_state', t.resulting_state, "
    "'approval_policy', t.approval_policy, "
    "'parameter_schema', t.parameter_schema, "
    "'effect_schema', t.effect_schema, "
    "'execution_adapter', t.execution_adapter, "
    "'adapter_config', t.adapter_config, "
    "'side_effect_kind', t.side_effect_kind, "
    "'status', t.status)"
)

_BACKFILL_SQL = f"""
INSERT INTO {_TABLE} (
    id, tenant_id, project_id, project_branch_id, operation_type_id,
    revision, definition, definition_sha256, created_by, created_at
)
SELECT
    gen_random_uuid(), t.tenant_id, t.project_id, t.project_branch_id, t.id,
    1, d.definition, {DEFINITION_SHA256_SQL.format(definition="d.definition")}, NULL, now()
FROM ontology_operation_type_definitions AS t
CROSS JOIN LATERAL (SELECT {_DEFINITION_SQL} AS definition) AS d
WHERE NOT EXISTS (
    SELECT 1 FROM {_TABLE} AS existing WHERE existing.operation_type_id = t.id
)
"""


def _add_constraint(name: str, definition: str) -> str:
    return (
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint "
        f"WHERE conname = '{name}' AND conrelid = '{_RUNS}'::regclass) THEN "
        f"ALTER TABLE {_RUNS} ADD CONSTRAINT {name} {definition} NOT VALID; "
        "END IF; END $$"
    )


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_type_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("definition", postgresql.JSONB(), nullable=False),
        sa.Column("definition_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("revision >= 1", name="ck_ontology_operation_type_revision_number"),
        sa.CheckConstraint(
            "definition_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_ontology_operation_type_revision_sha256",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(definition) = 'object'",
            name="ck_ontology_operation_type_revision_object",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["operation_type_id"],
            ["ontology_operation_type_definitions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "uq_ontology_operation_type_revision_number",
        _TABLE,
        ["operation_type_id", "revision"],
        unique=True,
    )
    op.create_index(
        "ix_ontology_operation_type_revisions_project_branch_id",
        _TABLE,
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.create_index("ix_ontology_operation_type_revisions_tenant_id", _TABLE, ["tenant_id"])
    op.create_index("ix_ontology_operation_type_revisions_project_id", _TABLE, ["project_id"])
    op.create_index("ix_ontology_operation_type_revisions_created_by", _TABLE, ["created_by"])
    op.execute(OPERATION_TYPE_REVISION_IMMUTABLE_FUNCTION_SQL)
    op.execute(OPERATION_TYPE_REVISION_IMMUTABLE_TRIGGER_SQL)
    op.execute(_BACKFILL_SQL)

    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {_RUNS} "
            "ADD COLUMN IF NOT EXISTS operation_type_revision_id uuid, "
            "ADD COLUMN IF NOT EXISTS executed_operation_type_revision_id uuid, "
            "ADD COLUMN IF NOT EXISTS function_source_sha256 varchar(64)",
            _add_constraint(
                "ontology_operation_runs_operation_type_revision_id_fkey",
                f"FOREIGN KEY (operation_type_revision_id) REFERENCES {_TABLE}(id)",
            ),
            _add_constraint(
                "ontology_operation_runs_executed_operation_type_revision_id_fkey",
                f"FOREIGN KEY (executed_operation_type_revision_id) REFERENCES {_TABLE}(id)",
            ),
            _add_constraint(
                "ck_ontology_operation_run_function_source_sha256",
                "CHECK (function_source_sha256 ~ '^[0-9a-f]{64}$')",
            ),
            f"ALTER TABLE {_RUNS} VALIDATE CONSTRAINT "
            "ontology_operation_runs_operation_type_revision_id_fkey",
            f"ALTER TABLE {_RUNS} VALIDATE CONSTRAINT "
            "ontology_operation_runs_executed_operation_type_revision_id_fkey",
            f"ALTER TABLE {_RUNS} VALIDATE CONSTRAINT "
            "ck_ontology_operation_run_function_source_sha256",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_ontology_operation_runs_operation_type_revision_id "
            f"ON {_RUNS} (operation_type_revision_id)",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_ontology_operation_runs_executed_operation_type_revision_id "
            f"ON {_RUNS} (executed_operation_type_revision_id)",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "DROP INDEX CONCURRENTLY IF EXISTS "
            "ix_ontology_operation_runs_executed_operation_type_revision_id",
            "DROP INDEX CONCURRENTLY IF EXISTS "
            "ix_ontology_operation_runs_operation_type_revision_id",
            f"ALTER TABLE {_RUNS} "
            "DROP CONSTRAINT IF EXISTS ck_ontology_operation_run_function_source_sha256, "
            "DROP CONSTRAINT IF EXISTS "
            "ontology_operation_runs_executed_operation_type_revision_id_fkey, "
            "DROP CONSTRAINT IF EXISTS ontology_operation_runs_operation_type_revision_id_fkey, "
            "DROP COLUMN IF EXISTS function_source_sha256, "
            "DROP COLUMN IF EXISTS executed_operation_type_revision_id, "
            "DROP COLUMN IF EXISTS operation_type_revision_id",
        ],
    )
    op.drop_table(_TABLE)
    op.execute("DROP FUNCTION IF EXISTS reject_ontology_operation_type_revision_rewrite()")
