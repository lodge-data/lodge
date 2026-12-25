"""Record what a mapping purge removes: every output, or only its links.

Revision ID: 0910_mapping_purge_scope
Revises: 0909_read_input_bookkeeping
"""

from alembic import op

revision = "0910_mapping_purge_scope"
down_revision = "0909_read_input_bookkeeping"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A constant default is a metadata-only addition, and the CHECK scans a
    # small run table. Purge workers heartbeat this table, so the brief ACCESS
    # EXCLUSIVE gives up rather than queue every reader behind it.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE tabular_ontology_mapping_purge_runs
            ADD COLUMN scope varchar(16) NOT NULL DEFAULT 'all',
            ADD CONSTRAINT ck_tabular_mapping_purge_scope
                CHECK (scope IN ('all', 'links'))
    """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        ALTER TABLE tabular_ontology_mapping_purge_runs
            DROP CONSTRAINT ck_tabular_mapping_purge_scope,
            DROP COLUMN scope
    """)
