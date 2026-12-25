"""Test-run write scope for the ephemeral pipeline sandbox.

Managed-pipeline test runs now execute identically to live runs; every
ontology row they write (entities, relationships, object states, operation
runs) is stamped with the pipeline run id so live readers exclude it and the
per-definition test-artifact purge can delete it. Nullable + partial index:
live rows stay NULL and pay nothing.

Revision ID: 0350
Revises: 0349
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0350"
down_revision = "0349"
branch_labels = None
depends_on = None

_TABLES = (
    "entities",
    "entity_relationships",
    "ontology_object_states",
    "ontology_operation_runs",
)


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("test_run_id", UUID(as_uuid=True), nullable=True),
        )
        op.create_index(
            f"ix_{table}_test_run_id",
            table,
            ["test_run_id"],
            postgresql_where=sa.text("test_run_id IS NOT NULL"),
        )


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_test_run_id", table_name=table)
        op.drop_column(table, "test_run_id")
