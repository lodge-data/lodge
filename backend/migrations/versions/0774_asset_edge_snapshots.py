"""Record source snapshots that re-observe a lineage edge beside it.

Tabular row lineage pinned each source snapshot's transaction into the edge
locator, so every re-ingest of a table wrote one more ``asset_edges`` row per
row it still contained. ``asset_edge_snapshots`` holds those pins, one narrow
row per (edge, snapshot), so the edge itself is written once per row. Existing
pinned edges are folded into this table by
``backend.scripts.repairs.compact_tabular_lineage_snapshots`` after deploy, not here:
the fold rewrites millions of rows and must not hold a migration open.

A pin is visible only while its edge is: the restrictive policy re-reads the
edge under the caller's own row security.
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0774"
down_revision = "0773"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        """
        CREATE TABLE asset_edge_snapshots (
            tenant_id UUID,
            edge_id UUID NOT NULL REFERENCES asset_edges (id) ON DELETE CASCADE,
            transaction_id UUID NOT NULL,
            materialization_run_id UUID,
            edge_metadata JSONB,
            emitter_kind VARCHAR(32) NOT NULL DEFAULT 'system',
            model_id VARCHAR(64),
            conversation_id UUID,
            created_by UUID REFERENCES users (id),
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            PRIMARY KEY (edge_id, transaction_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_asset_edge_snapshots_tenant_id ON asset_edge_snapshots (tenant_id)")
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "asset_edge_snapshots"
    )
    for statement in install_statements(table):
        op.execute(statement)
    op.execute(
        "CREATE POLICY lodge_edge_snapshot_access ON asset_edge_snapshots AS RESTRICTIVE "
        "FOR ALL USING (EXISTS (SELECT 1 FROM asset_edges edge WHERE edge.id = edge_id)) "
        "WITH CHECK (EXISTS (SELECT 1 FROM asset_edges edge WHERE edge.id = edge_id))"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM asset_edge_snapshots) THEN
        RAISE EXCEPTION 'asset_edge_snapshots holds lineage pins; unfold them before downgrading';
      END IF;
    END $$""")
    op.execute("DROP TABLE asset_edge_snapshots")
