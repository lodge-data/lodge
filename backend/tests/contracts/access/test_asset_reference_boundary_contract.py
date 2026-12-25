"""Cross-kind metadata and pipeline children cannot outlive source admission."""

from sqlalchemy import text

from backend.modules.assets.registry import all_kinds


def test_reference_reader_uses_invoker_policies_for_every_registered_kind(owner_engine):
    with owner_engine.connect() as connection:
        options = connection.scalar(
            text(
                "SELECT reloptions FROM pg_class WHERE "
                "oid='lodge_visible_asset_references'::regclass"
            )
        )
        dependencies = set(
            connection.scalars(
                text(
                    "SELECT DISTINCT c.relname FROM pg_depend d JOIN pg_rewrite r ON r.oid=d.objid "
                    "JOIN pg_class c ON c.oid=d.refobjid WHERE r.ev_class="
                    "'lodge_visible_asset_references'::regclass "
                    "AND d.refclassid='pg_class'::regclass"
                )
            )
        )
    assert "security_invoker=true" in options
    assert {module.table_name for module in all_kinds()} <= dependencies


def test_pipeline_children_and_asset_references_have_restrictive_read_and_write_policies(
    owner_engine,
):
    metadata = {
        "asset_tags",
        "project_asset_pins",
        "asset_notes",
        "asset_comments",
        "asset_custom_field_values",
    }
    pipeline = {
        "managed_pipeline_definition_versions",
        "managed_pipeline_nodes",
        "managed_pipeline_triggers",
        "managed_pipeline_runs",
        "managed_pipeline_run_nodes",
        "managed_pipeline_backfills",
        "managed_pipeline_writeback_effects",
        "managed_pipeline_external_trigger_deliveries",
        "managed_pipeline_run_events",
        "managed_pipeline_external_trigger_credentials",
    }
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT c.relname,p.polname,p.polcmd,p.polpermissive,c.relrowsecurity "
                "FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid "
                "WHERE p.polname LIKE 'lodge_reference_%' OR p.polname LIKE 'lodge_definition_%'"
            )
        ).all()
    for table, prefix in [(name, "lodge_reference_") for name in metadata] + [
        (name, "lodge_definition_") for name in pipeline
    ]:
        scoped = [
            row for row in policies if row.relname == table and row.polname.startswith(prefix)
        ]
        assert {row.polcmd for row in scoped} == {"r", "a", "w", "d"}, table
        assert all(not row.polpermissive and row.relrowsecurity for row in scoped), table
