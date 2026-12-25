"""Give asyncpg vector collections source-derived tenant and record access policies."""

from importlib import import_module
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0681"
down_revision = "0680a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0681_vector_access.sql"
    op.execute(source.read_text())
    connection = op.get_bind()
    collections = (
        connection.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind = 'r' AND EXISTS ("
                "SELECT 1 FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid "
                "WHERE a.attrelid = c.oid AND a.attname = 'embedding' AND t.typname = 'vector') "
                "AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
                "AND a.attname = 'metadata' AND NOT a.attisdropped)"
            )
        )
        .scalars()
        .all()
    )
    for name in collections:
        connection.execute(text("SELECT lodge_secure_vector_collection(:name)"), {"name": name})
    op.execute(source.with_name("0681_vector_candidates.sql").read_text())


def downgrade() -> None:
    connection = op.get_bind()
    names = (
        connection.execute(text("SELECT table_name FROM vector_access_collections")).scalars().all()
    )
    for name in names:
        quoted = connection.dialect.identifier_preparer.quote(name)
        governed = connection.execute(
            text(f"SELECT EXISTS (SELECT 1 FROM {quoted} WHERE access_tuple_id IS NOT NULL)")
        ).scalar_one()
        if governed:
            raise RuntimeError(
                "cannot remove vector access policies while restricted vectors exist"
            )
    op.execute("DROP FUNCTION lodge_vector_candidate_ids(text, vector, jsonb, text[], integer)")
    for parent in ("documents", "document_workspaces", "entities"):
        op.execute(f"DROP TRIGGER lodge_propagate_vector_access ON {parent}")
        op.execute(f"DROP TRIGGER lodge_delete_vector_access ON {parent}")
    for name in names:
        quoted = connection.dialect.identifier_preparer.quote(name)
        op.execute(f"DROP TRIGGER lodge_vector_access ON {quoted}")
        op.execute(f"DROP POLICY lodge_vector_access ON {quoted}")
        for policy in (
            "lodge_tenant_read_open",
            "lodge_tenant_insert",
            "lodge_tenant_update",
            "lodge_tenant_delete",
        ):
            op.execute(f"DROP POLICY {policy} ON {quoted}")
        op.execute(f"ALTER TABLE {quoted} DISABLE ROW LEVEL SECURITY")
        op.execute(
            f"ALTER TABLE {quoted} DROP COLUMN tenant_id, DROP COLUMN project_id, "
            "DROP COLUMN own_access_tuple_id, DROP COLUMN access_tuple_id, "
            "DROP COLUMN access_source_kind, DROP COLUMN access_source_id, "
            "DROP COLUMN access_source_valid"
        )
    previous = import_module("backend.migrations.versions.0630_runtime_role_privileged_functions")
    op.execute(previous._FUNCTIONS["lodge_ensure_vector_collection(text, integer, integer)"])
    op.execute("DROP FUNCTION lodge_propagate_vector_access()")
    op.execute("DROP FUNCTION lodge_secure_vector_collection(text)")
    op.execute("DROP FUNCTION lodge_vector_access_guard()")
    op.execute("DROP TABLE vector_access_collections")
