"""Record what each computed property value was derived from.

Operation property effects and pipeline ``property_writeback`` steps write
per-value provenance naming their run. This table holds what that run read:
one row per input entity with each input property's value fingerprint and the
entity's valid-time window at read time, so a computed value can be reported
stale once an input changes. Rows inherit tenant and branch scope from their
run and cascade with it.

Tenant row security is installed like every other tenant table.

Revision ID: 0853_computed_value_inputs
Revises: 0852_publication_evidence_docs
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0853_computed_value_inputs"
down_revision = "0852_publication_evidence_docs"
branch_labels = None
depends_on = None

_TABLE = "computed_value_inputs"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "operation_run_id",
            sa.Uuid(),
            sa.ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "pipeline_run_id",
            sa.Uuid(),
            sa.ForeignKey("managed_pipeline_runs.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("node_key", sa.String(length=256), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("property_fingerprints", postgresql.JSONB(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(operation_run_id IS NOT NULL AND pipeline_run_id IS NULL AND node_key IS NULL)"
            " OR (operation_run_id IS NULL AND pipeline_run_id IS NOT NULL"
            " AND node_key IS NOT NULL)",
            name="ck_computed_value_inputs_one_producer",
        ),
    )
    op.create_index(
        "uq_computed_value_inputs_operation_entity",
        _TABLE,
        ["operation_run_id", "entity_id"],
        unique=True,
        postgresql_where=sa.text("operation_run_id IS NOT NULL"),
    )
    op.create_index(
        "uq_computed_value_inputs_pipeline_entity",
        _TABLE,
        ["pipeline_run_id", "node_key", "entity_id"],
        unique=True,
        postgresql_where=sa.text("pipeline_run_id IS NOT NULL"),
    )
    op.create_index("ix_computed_value_inputs_tenant_id", _TABLE, ["tenant_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
