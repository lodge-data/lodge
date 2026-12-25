"""Fail closed while classification changes apply and grant inputs refresh."""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0693"
down_revision = "0692"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0693_access_refresh_barriers.sql"
    op.execute(source.read_text())
    for kind, table in (("entity", "entities"), ("relationship", "entity_relationships")):
        op.execute(
            f"CREATE TRIGGER lodge_access_related_insert AFTER INSERT ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION lodge_private.on_related_record_insert('{kind}')"
        )
    assets = import_module("backend.migrations.versions.0688_logical_asset_access")._ASSETS
    parents = import_module("backend.migrations.versions.0680a_record_access_policies")._PARENTS
    kinds_by_table = {table: kind for kind, table in assets.items()}
    targets = {table: [(kind, "id")] for kind, table in assets.items() if kind != "model_studio"}
    for table, links in parents.items():
        targets.setdefault(table, []).extend(
            (kinds_by_table[parent], column) for parent, column in links
        )
    for table, links in targets.items():
        conditions = " AND ".join(
            f"({column} IS NULL OR {column} <> ALL (ARRAY(SELECT lodge_access_held_ids('{kind}'))))"
            for kind, column in links
        )
        op.execute(
            f"CREATE POLICY lodge_access_record_hold ON {table} AS RESTRICTIVE FOR SELECT USING "
            f"({conditions})"
        )
    for table in (
        "asset_versions",
        "collab_documents",
        "workspace_snapshots",
        "datatable_schema_snapshots",
        "ontology_operation_input_snapshots",
    ):
        op.execute(
            f"CREATE POLICY lodge_access_record_hold ON {table} AS RESTRICTIVE FOR SELECT "
            f"USING (id <> ALL (ARRAY(SELECT lodge_access_held_history('{table}'))))"
        )
    for table in (
        op.get_bind().execute(text("SELECT table_name FROM vector_access_collections")).scalars()
    ):
        op.execute(
            f"CREATE POLICY lodge_access_record_hold ON {table} AS RESTRICTIVE FOR SELECT "
            "USING (access_source_id <> ALL (ARRAY(SELECT id FROM lodge_access_held_targets())))"
        )
    # Include content descendants and saved history, not just registry roots.
    tables = (
        op.get_bind()
        .execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition "
                "AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
                "AND a.attname = 'access_tuple_id' AND NOT a.attisdropped) "
                "AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
                "AND a.attname = 'project_id' AND NOT a.attisdropped)"
            )
        )
        .scalars()
    )
    quote = op.get_bind().dialect.identifier_preparer.quote
    for table in tables:
        op.execute(
            f"CREATE POLICY lodge_access_refresh_barrier ON {quote(table)} AS RESTRICTIVE "
            "FOR SELECT USING (project_id <> ALL (ARRAY(SELECT lodge_pending_access_projects())))"
        )


def downgrade() -> None:
    raise RuntimeError("access refresh barriers cannot be removed from an active governed database")
