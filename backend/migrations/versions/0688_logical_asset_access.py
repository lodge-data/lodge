"""Keep direct access requirements consistent across physical branch copies."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0688"
down_revision = "0687"
branch_labels = None
depends_on = None

# Frozen migration inventory; registration contracts cover new asset kinds.
_ASSETS = {
    "entity": "entities",
    "relationship": "entity_relationships",
    "connector": "connector_configs",
    "datatable": "data_tables",
    "model": "model_assets",
    "document": "documents",
    "web_corpus": "web_corpora",
    "file": "files",
    "video": "videos",
    "tabular_ontology_mapping": "tabular_ontology_mappings",
    "network_graph_projection": "network_graph_projections",
    "document_workspace": "document_workspaces",
    "video_workspace": "video_workspaces",
    "network_mapping": "network_mappings",
    "conversation": "conversations",
    "ontology_operation": "ontology_operation_runs",
    "network_workspace": "network_workspaces",
    "spreadsheet_workspace": "spreadsheet_workspaces",
    "ontology_workspace": "ontology_workspaces",
    "app_workspace": "app_workspaces",
    "published_dataset": "published_datasets",
    "transform": "transforms",
    "workflow_automation": "managed_pipeline_definitions",
}


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0688_logical_asset_access.sql"
    op.execute(source.read_text())
    for kind, table in _ASSETS.items():
        op.execute(
            f"CREATE TRIGGER zz_lodge_existing_asset_access BEFORE INSERT OR UPDATE OF "
            f"project_id, id ON {table} FOR EACH ROW EXECUTE FUNCTION "
            f"lodge_private.preserve_existing_asset_access('{kind}')"
        )
        op.execute(
            f"CREATE TRIGGER lodge_sync_logical_access AFTER INSERT OR UPDATE OF "
            f"own_access_tuple_id, project_id, id ON {table} FOR EACH ROW EXECUTE FUNCTION "
            f"lodge_private.sync_logical_asset_access('{kind}')"
        )
    op.execute(
        "CREATE TRIGGER lodge_inherit_branch_access AFTER INSERT OR UPDATE OF "
        "resource_kind, resource_id, logical_resource_id, change_type ON project_branch_changes "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.inherit_branch_access()"
    )
    for kind, table in _ASSETS.items():
        op.get_bind().execute(
            text(
                f"SELECT lodge_private.register_logical_asset_access(r.project_id, :kind, r.id) "
                f"FROM {table} r WHERE r.access_tuple_id IS NOT NULL "
                "AND r.own_access_tuple_id IS NOT NULL AND EXISTS ("
                "SELECT 1 FROM project_branch_changes c WHERE c.project_id = r.project_id "
                "AND c.resource_kind = :kind AND c.resource_id <> c.logical_resource_id "
                "AND (c.resource_id = r.id OR c.logical_resource_id = r.id))"
            ),
            {"kind": kind},
        )


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot deactivate logical access inheritance while access tuples exist")
    op.execute("DROP TRIGGER lodge_inherit_branch_access ON project_branch_changes")
    for table in _ASSETS.values():
        op.execute(f"DROP TRIGGER lodge_sync_logical_access ON {table}")
        op.execute(f"DROP TRIGGER zz_lodge_existing_asset_access ON {table}")
    op.execute("DROP FUNCTION lodge_private.inherit_branch_access()")
    op.execute("DROP FUNCTION lodge_private.sync_logical_asset_access()")
    op.execute("DROP FUNCTION lodge_private.preserve_existing_asset_access()")
    op.execute("DROP FUNCTION lodge_private.register_logical_asset_access(uuid, text, uuid)")
    op.execute("DROP TABLE lodge_private.asset_access_instances")
    op.execute("DROP TABLE lodge_private.logical_asset_access")
    op.execute("DROP FUNCTION lodge_private.propagate_logical_asset_access()")
    op.execute("DROP FUNCTION lodge_private.apply_logical_asset_access(uuid, text, uuid, uuid)")
    op.execute("DROP FUNCTION lodge_private.access_asset_table(text)")
