"""Place every asset in a folder, carry folder requirements, and backfill the root."""

from pathlib import Path

from alembic import op

revision = "0731"
down_revision = "0730"
branch_labels = None
depends_on = None

# Frozen migration inventory of the kinds a Library folder holds. Ontology
# records, relationships, connectors and other kinds without a Library entry are
# governed by classification rules and are not placed.
_ASSETS = {
    "datatable": "data_tables",
    "model": "model_assets",
    "document": "documents",
    "file": "files",
    "video": "videos",
    "network_mapping": "network_mappings",
    "document_workspace": "document_workspaces",
    "video_workspace": "video_workspaces",
    "network_workspace": "network_workspaces",
    "spreadsheet_workspace": "spreadsheet_workspaces",
    "ontology_workspace": "ontology_workspaces",
    "app_workspace": "app_workspaces",
    "published_dataset": "published_datasets",
    "transform": "transforms",
    "workflow_automation": "managed_pipeline_definitions",
}


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0731_folder_placements.sql"
    op.execute(source.read_text())
    op.execute("SELECT lodge_private.project_root_folder(id) FROM projects")
    for kind, table in _ASSETS.items():
        op.execute(
            f"INSERT INTO asset_folder_placements (tenant_id, project_id, asset_kind, "
            f"logical_asset_id, folder_id, access_tuple_id, trashed_at, trash_id, trash_root) "
            f"SELECT t.tenant_id, t.project_id, '{kind}', t.id, r.id, t.access_tuple_id, "
            f"CASE WHEN t.archived_at IS NULL THEN NULL ELSE now() END, "
            f"CASE WHEN t.archived_at IS NULL THEN NULL ELSE gen_random_uuid() END, "
            f"t.archived_at IS NOT NULL "
            f"FROM {table} t JOIN asset_folders r "
            f"ON r.project_id = t.project_id AND r.parent_id IS NULL "
            f"WHERE NOT EXISTS (SELECT 1 FROM project_branch_changes c "
            f"WHERE c.project_id = t.project_id AND c.resource_kind = '{kind}' "
            f"AND c.resource_id = t.id AND c.logical_resource_id <> c.resource_id) "
            f"ON CONFLICT DO NOTHING"
        )
    op.execute(
        "SELECT lodge_private.refresh_folder_content(r.project_id, r.id) "
        "FROM asset_folders r WHERE r.parent_id IS NULL"
    )
    for kind, table in _ASSETS.items():
        op.execute(
            f"CREATE CONSTRAINT TRIGGER lodge_place_new_asset AFTER INSERT ON {table} "
            f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            f"EXECUTE FUNCTION lodge_private.place_new_asset('{kind}')"
        )
        # No column list: the record-access guard derives access_tuple_id in a
        # BEFORE trigger when own_access_tuple_id changes, and an UPDATE OF
        # trigger fires only for columns the statement itself sets.
        op.execute(
            f"CREATE TRIGGER lodge_mirror_asset_tuple AFTER UPDATE "
            f"ON {table} FOR EACH ROW "
            f"WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id) "
            f"EXECUTE FUNCTION lodge_private.mirror_asset_tuple('{kind}')"
        )
        op.execute(
            f"CREATE TRIGGER lodge_sync_asset_trash AFTER UPDATE OF archived_at "
            f"ON {table} FOR EACH ROW "
            f"WHEN (OLD.archived_at IS DISTINCT FROM NEW.archived_at) "
            f"EXECUTE FUNCTION lodge_private.sync_asset_trash('{kind}')"
        )
        op.execute(
            f"CREATE TRIGGER lodge_drop_asset_placement AFTER DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION lodge_private.drop_asset_placement('{kind}')"
        )


def downgrade() -> None:
    for table in _ASSETS.values():
        for trigger in (
            "lodge_place_new_asset",
            "lodge_mirror_asset_tuple",
            "lodge_sync_asset_trash",
            "lodge_drop_asset_placement",
        ):
            op.execute(f"DROP TRIGGER {trigger} ON {table}")
    op.execute("DELETE FROM access_requirement_contributions WHERE source_kind = 'folder'")
    op.execute("DELETE FROM asset_folder_placements")
    for signature in (
        "lodge_private.drop_asset_placement()",
        "lodge_private.sync_asset_trash()",
        "lodge_private.mirror_asset_tuple()",
        "lodge_private.place_new_asset()",
        "lodge_private.reroot_placement(uuid, text, uuid, uuid)",
        "lodge_private.placement_logical_id(uuid, text, uuid)",
        "lodge_private.apply_folder_contribution(uuid, text, uuid, uuid, uuid)",
        "lodge_private.process_folder_dirty()",
        "lodge_private.refresh_folder_content(uuid, uuid)",
        "lodge_private.add_folder_content(uuid, uuid, uuid)",
        "lodge_private.mark_folder_dirty(uuid, uuid)",
        "lodge_private.folder_visible_to_caller(uuid)",
    ):
        op.execute(f"DROP FUNCTION {signature} CASCADE")
