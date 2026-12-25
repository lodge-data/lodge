"""Make sealed marking decisions sticky and require authenticated dual removal."""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0701"
down_revision = "0700"
branch_labels = None
depends_on = None

# Frozen additional payload ownership, alongside the existing history inventory.
_PAYLOADS = (
    ("data_table_transactions", "datatable", "datatable_id"),
    ("data_table_files", "datatable", "datatable_id"),
    ("data_table_branches", "datatable", "datatable_id"),
    ("entity_restricted_properties", "entity", "entity_id"),
    ("entity_restricted_properties", "relationship", "relationship_id"),
    ("document_workspace_attachments", "document_workspace", "workspace_id"),
    ("managed_pipeline_nodes", "workflow_automation", "definition_id"),
    ("managed_pipeline_triggers", "workflow_automation", "definition_id"),
    ("messages", "conversation", "conversation_id"),
)
_PROJECTIONS = (
    "public.access_requirement_contributions",
    "lodge_private.property_rule_contributions",
    "lodge_private.operation_rule_contributions",
)


def _clocks():
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    parents = {(table, kind, "id") for kind, table in assets.items()} | set(_PAYLOADS)
    parents.update(
        (row.table_name, row.asset_kind, row.parent_column)
        for row in op.get_bind().execute(
            text("SELECT * FROM lodge_private.history_payload_sources()")
        )
    )
    return sorted(parents)


def upgrade() -> None:
    directory = Path(__file__).parents[1] / "sql"
    op.execute((directory / "0701_sealed_requirements.sql").read_text())
    op.execute((directory / "0701_sealed_removal.sql").read_text())
    op.execute((directory / "0701_sealed_payload_versions.sql").read_text())
    for table in _PROJECTIONS:
        op.execute(
            f"CREATE TRIGGER lodge_capture_seal AFTER INSERT OR UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION lodge_private.capture_sealed_requirement()"
        )
        op.execute(
            f"CREATE TRIGGER lodge_guard_seal BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_sealed_projection()"
        )
    for index, (table, kind, column) in enumerate(_clocks()):
        for action in ("insert", "update", "delete"):
            references = {
                "insert": "NEW TABLE AS new_content",
                "update": "OLD TABLE AS old_content NEW TABLE AS new_content",
                "delete": "OLD TABLE AS old_content",
            }[action]
            op.execute(
                f"CREATE TRIGGER lodge_seal_clock_{index}_{action} "
                f"AFTER {action} ON public.{table} "
                f"REFERENCING {references} FOR EACH STATEMENT EXECUTE FUNCTION "
                f"lodge_private.clock_sealed_content('{kind}','{column}')"
            )
        if column == "id":
            op.execute(
                f"CREATE TRIGGER zzz_lodge_restore_seal AFTER INSERT ON public.{table} "
                f"FOR EACH ROW EXECUTE FUNCTION lodge_private.restore_live_seal('{kind}')"
            )


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS(SELECT 1 FROM lodge_private.sealed_requirements)")):
        raise RuntimeError("Sealed decisions and authenticated removal evidence must be retained")
    for index, (table, _, column) in enumerate(_clocks()):
        for action in ("insert", "update", "delete"):
            op.execute(f"DROP TRIGGER lodge_seal_clock_{index}_{action} ON public.{table}")
        if column == "id":
            op.execute(f"DROP TRIGGER zzz_lodge_restore_seal ON public.{table}")
    for table in _PROJECTIONS:
        op.execute(f"DROP TRIGGER lodge_capture_seal ON {table}")
        op.execute(f"DROP TRIGGER lodge_guard_seal ON {table}")
    for table, trigger in (
        ("collab_documents", "lodge_sealed_collab_changed"),
        ("project_branch_changes", "lodge_sealed_branch_changed"),
        ("project_main_members", "lodge_sealed_main_changed"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON public.{table}")
    for signature in (
        "lodge_list_sealed_requirements(uuid,integer,uuid,uuid)",
        "lodge_approve_sealed_removal(uuid,uuid,bigint,text,text)",
        "lodge_withdraw_sealed_removal(uuid,uuid,uuid)",
        "lodge_private.publish_sealed_removal(uuid,integer)",
        "lodge_private.sealed_remove_authorized(uuid,uuid,uuid)",
        "lodge_private.restore_live_seal()",
        "lodge_private.clock_sealed_pointer()",
        "lodge_private.bump_sealed_source(uuid,text,uuid)",
        "lodge_private.clock_sealed_content()",
        "lodge_private.guard_sealed_projection()",
        "lodge_private.capture_sealed_requirement()",
        "lodge_private.sealed_requirement_digest(uuid)",
    ):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute(
        "DROP TABLE lodge_private.sealed_removal_approvals,lodge_private.sealed_requirements"
    )
    op.execute("DROP TRIGGER lodge_sealed_key_mode ON public.access_keys")
    op.execute("DROP FUNCTION lodge_private.guard_sealed_key()")
    op.execute("ALTER TABLE public.access_keys DROP COLUMN sealed")
