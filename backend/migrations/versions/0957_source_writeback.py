"""Write Lodge edits back to the source rows they came from.

Adds each mapping's write-back settings (conflict policy, what to do when a
value cannot be written, and per-property source columns and value maps) and
the append-only record of every write-back attempt.

Revision ID: 0957_source_writeback
Revises: 0956_tenant_data_exports
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0957_source_writeback"
down_revision = "0956_tenant_data_exports"
branch_labels = None
depends_on = None

_TABLE = "source_writebacks"


def upgrade() -> None:
    # A constant default: Postgres stores it in the catalog, so adding the
    # column rewrites no mapping row and takes only a brief lock.
    op.execute(
        "ALTER TABLE tabular_ontology_mappings "
        "ADD COLUMN source_writeback jsonb NOT NULL DEFAULT '{}'::jsonb"
    )
    op.execute(f"""
        CREATE TABLE {_TABLE} (
            id uuid PRIMARY KEY,
            tenant_id uuid,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            project_branch_id uuid,
            mapping_id uuid REFERENCES tabular_ontology_mappings(id) ON DELETE SET NULL,
            entity_id uuid,
            property_name varchar(256) NOT NULL,
            source_datatable_id uuid REFERENCES data_tables(id) ON DELETE SET NULL,
            source_row_id varchar(128),
            source_column varchar(256),
            connector_id uuid REFERENCES connector_configs(id) ON DELETE SET NULL,
            connector_type varchar(64),
            location text,
            read_value jsonb,
            lodge_value jsonb,
            source_value jsonb,
            source_current_value jsonb,
            status varchar(32) NOT NULL,
            reason text,
            operation_run_id uuid,
            actor_id uuid REFERENCES users(id) ON DELETE SET NULL,
            resolved_at timestamptz,
            resolved_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL
        );
        CREATE INDEX ix_source_writebacks_project_created
            ON {_TABLE} (project_id, created_at);
        CREATE INDEX ix_source_writebacks_entity ON {_TABLE} (entity_id, property_name);
        CREATE INDEX ix_source_writebacks_mapping_id ON {_TABLE} (mapping_id);
        CREATE INDEX ix_source_writebacks_open ON {_TABLE} (mapping_id, created_at)
            WHERE status = 'not_written' AND resolved_at IS NULL;
        CREATE INDEX ix_source_writebacks_source_datatable_id
            ON {_TABLE} (source_datatable_id) WHERE source_datatable_id IS NOT NULL;
        CREATE INDEX ix_source_writebacks_connector_id
            ON {_TABLE} (connector_id) WHERE connector_id IS NOT NULL;
        CREATE INDEX ix_source_writebacks_actor_id
            ON {_TABLE} (actor_id) WHERE actor_id IS NOT NULL;
        CREATE INDEX ix_source_writebacks_resolved_by
            ON {_TABLE} (resolved_by) WHERE resolved_by IS NOT NULL;
    """)
    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
    op.execute("ALTER TABLE tabular_ontology_mappings DROP COLUMN source_writeback")
