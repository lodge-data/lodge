"""Bounded retry for materializations handed back on access-input contention."""

from alembic import op

revision = "0900_materialization_contention"
down_revision = "0899_public_app_type_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Both columns are metadata-only additions: a constant default and a
    # nullable column rewrite nothing. Workers heartbeat this table, so the
    # brief ACCESS EXCLUSIVE gives up rather than queue every reader behind it.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE tabular_ontology_materialization_runs
            ADD COLUMN contention_deferrals integer NOT NULL DEFAULT 0,
            ADD COLUMN dispatch_not_before timestamptz
    """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE tabular_ontology_materialization_runs
            DROP COLUMN dispatch_not_before,
            DROP COLUMN contention_deferrals
    """)
