"""Store protected entity and relationship values behind their own database policy."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0694"
down_revision = "0693"
branch_labels = None
depends_on = None


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    op.execute((folder / "0694_access_property_values.sql").read_text())
    op.execute((folder / "0694_access_property_history.sql").read_text())
    bind = op.get_bind()
    for table in tenant_tables(bind):
        if table.name in ("entity_restricted_properties", "access_column_requirements"):
            for statement in install_statements(table):
                op.execute(statement)
    op.execute("DROP POLICY lodge_property_tenant ON entity_restricted_properties")
    op.execute("DROP POLICY lodge_column_tenant ON access_column_requirements")
    quote = bind.dialect.identifier_preparer.quote
    mirrors = bind.execute(
        text(
            "SELECT DISTINCT c.relname, a.attname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_attribute a ON a.attrelid = c.oid "
            "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition "
            "AND a.attname IN ('entity_id','relationship_id') AND NOT a.attisdropped "
            "AND c.relname <> 'entity_restricted_properties'"
        )
    ).all()
    for table, column in mirrors:
        hidden_kind = "entities" if column == "entity_id" else "relationships"
        op.execute(
            f"CREATE POLICY lodge_property_mirror_{column}_read ON {quote(table)} AS RESTRICTIVE "
            f"FOR SELECT USING ({quote(column)} IS NULL OR {quote(column)} <> ALL "
            f"(ARRAY(SELECT lodge_property_hidden_{hidden_kind}())))"
        )
    vectors = bind.execute(text("SELECT table_name FROM vector_access_collections")).scalars()
    for table in vectors:
        op.execute(
            f"CREATE POLICY lodge_property_vector_read ON {quote(table)} AS RESTRICTIVE "
            "FOR SELECT USING (access_source_kind <> 'entities' OR access_source_id <> ALL "
            "(ARRAY(SELECT lodge_property_hidden_entities())))"
        )


def downgrade() -> None:
    raise RuntimeError("protected property storage cannot be downgraded without declassification")
