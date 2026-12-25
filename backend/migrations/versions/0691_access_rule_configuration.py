"""Rules, authorities, principal links, verified claims and the governance work queue."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.core.ontology.branch_visibility import main_owned_sql

revision = "0691"
down_revision = "0690c"
branch_labels = None
depends_on = None

_TABLES = (
    "access_rules",
    "access_key_authorities",
    "access_principal_links",
    "principal_verified_claims",
    "access_work",
)


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0691_access_rule_configuration.sql"
    op.execute(
        source.read_text().replace(
            "%MAIN_OWNED_DATA_TABLE%", main_owned_sql("d", table="data_tables")
        )
    )
    for table in tenant_tables(op.get_bind()):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot deactivate access rules while access tuples exist")
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE {table} CASCADE")
    op.execute("DROP FUNCTION lodge_set_access_contributions(uuid, text, uuid, jsonb)")
    op.execute("DROP FUNCTION lodge_private.validate_access_configuration_scope()")
    op.execute("DROP TRIGGER lodge_access_vocabulary_delete_guard ON access_keys")
    op.execute("DROP TRIGGER lodge_access_vocabulary_delete_guard ON access_dimensions")
    op.execute("DROP FUNCTION lodge_access_vocabulary_delete_guard()")
    for relation in ("access_dimensions", "access_keys"):
        op.execute(f"DROP POLICY IF EXISTS lodge_access_no_insert ON {relation}")
        op.execute(f"DROP POLICY IF EXISTS lodge_access_no_update ON {relation}")
        op.execute(f"DROP POLICY IF EXISTS lodge_access_no_delete ON {relation}")
        op.execute(
            f"CREATE POLICY lodge_access_no_insert ON {relation} AS RESTRICTIVE "
            "FOR INSERT WITH CHECK (false)"
        )
        op.execute(
            f"CREATE POLICY lodge_access_no_update ON {relation} AS RESTRICTIVE "
            "FOR UPDATE USING (false) WITH CHECK (false)"
        )
        op.execute(
            f"CREATE POLICY lodge_access_no_delete ON {relation} AS RESTRICTIVE "
            "FOR DELETE USING (false)"
        )
    for relation in (
        "access_dimensions",
        "access_keys",
        "access_principal_grants",
        "access_tuples",
    ):
        op.execute(f"DROP POLICY IF EXISTS lodge_access_private ON {relation}")
        op.execute(
            f"CREATE POLICY lodge_access_private ON {relation} AS RESTRICTIVE "
            "FOR SELECT USING (false)"
        )
