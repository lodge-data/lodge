"""Include identity history in tenant portability exports.

Revision ID: 0825
Revises: 0824
"""

from alembic import op

revision = "0825"
down_revision = "0824"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fresh databases already load these entries from the reviewed 0738
    # manifest. Existing databases need the same change in their private copy.
    for previous, column in (
        ("archived_at", "archived_reason"),
        ("archived_reason", "fold_provenance"),
    ):
        op.execute(
            "UPDATE lodge_private.admin_export_manifest SET columns = "
            f"columns[1:array_position(columns, '{previous}')] || ARRAY['{column}'] || "
            f"columns[array_position(columns, '{previous}') + 1:] "
            "WHERE mode = 'tenant' AND label = 'entities' "
            f"AND NOT ('{column}' = ANY(columns))"
        )
    op.execute(
        """
        DO $migration$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM lodge_private.admin_export_manifest
                         WHERE mode = 'tenant' AND label = 'entity_graph_revision_elections') THEN
            UPDATE lodge_private.admin_export_manifest SET position = position + 1
              WHERE mode = 'tenant' AND position >= 19;
            INSERT INTO lodge_private.admin_export_manifest
              (mode, position, label, table_name, filter_column, columns, aliases,
               has_tenant, query_kind)
            VALUES ('tenant', 19, 'entity_graph_revision_elections',
                    'entity_graph_revision_elections', 'tenant_id',
                    ARRAY['tenant_id', 'created_at', 'updated_at', 'id', 'revision_id',
                          'survivor_entity_id', 'reason', 'source_decision_id',
                          'elected_in_revision_id'], '{}'::jsonb, true, 'direct');
          END IF;
        END $migration$
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $migration$
        BEGIN
          IF EXISTS (SELECT 1 FROM lodge_private.admin_export_manifest
                     WHERE mode = 'tenant' AND label = 'entity_graph_revision_elections') THEN
            DELETE FROM lodge_private.admin_export_manifest
              WHERE mode = 'tenant' AND label = 'entity_graph_revision_elections';
            UPDATE lodge_private.admin_export_manifest SET position = position - 1
              WHERE mode = 'tenant' AND position > 19;
          END IF;
        END $migration$
        """
    )
    op.execute(
        "UPDATE lodge_private.admin_export_manifest SET columns = "
        "array_remove(array_remove(columns, 'archived_reason'), 'fold_provenance') "
        "WHERE mode = 'tenant' AND label = 'entities'"
    )
