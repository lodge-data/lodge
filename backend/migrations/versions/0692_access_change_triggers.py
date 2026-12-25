"""Queue reclassification and grant refresh when the inputs of an access rule change."""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0692"
down_revision = "0691"
branch_labels = None
depends_on = None

_ASSETS = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
_PRINCIPAL_INPUTS = (
    "group_members",
    "project_members",
    "project_group_members",
    "tenant_role_grants",
    "access_principal_links",
    "principal_verified_claims",
)
_FUNCTIONS = (
    "lodge_private.on_principal_input_change()",
    "lodge_private.on_relationship_delete()",
    "lodge_private.on_record_update()",
    "lodge_private.on_record_insert()",
    "lodge_private.enqueue_principal_work(uuid, uuid, text, text)",
    "lodge_private.enqueue_record(uuid, uuid, text, text)",
    "lodge_private.rules_select(uuid, text)",
    "lodge_private.rules_watch(uuid, text)",
    "lodge_private.hold_access_record(uuid, text, uuid)",
)


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0692_access_change_triggers.sql"
    op.execute(source.read_text())
    for kind, table in _ASSETS.items():
        op.execute(
            f"CREATE TRIGGER lodge_access_on_insert AFTER INSERT ON {table} FOR EACH ROW "
            f"EXECUTE FUNCTION lodge_private.on_record_insert('{kind}')"
        )
        op.execute(
            f"CREATE TRIGGER lodge_access_on_update AFTER UPDATE ON {table} FOR EACH ROW "
            f"EXECUTE FUNCTION lodge_private.on_record_update('{kind}')"
        )
    op.execute(
        "CREATE TRIGGER lodge_access_on_delete AFTER DELETE ON entity_relationships "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.on_relationship_delete()"
    )
    for table in _PRINCIPAL_INPUTS:
        op.execute(
            f"CREATE TRIGGER lodge_access_principal_input AFTER INSERT OR UPDATE OR DELETE "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION lodge_private.on_principal_input_change()"
        )


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot deactivate access change tracking while access tuples exist")
    for table in _PRINCIPAL_INPUTS:
        op.execute(f"DROP TRIGGER lodge_access_principal_input ON {table}")
    op.execute("DROP TRIGGER lodge_access_on_delete ON entity_relationships")
    for kind, table in _ASSETS.items():
        op.execute(f"DROP TRIGGER lodge_access_on_update ON {table}")
        op.execute(f"DROP TRIGGER lodge_access_on_insert ON {table}")
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP TABLE lodge_private.access_record_holds")
