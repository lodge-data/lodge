"""Version and approve fixed-cohort benchmark definitions."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0697"
down_revision = "0696"
branch_labels = None
depends_on = None
_TABLES = {
    "access_aggregate_disclosure_policies": None,
    "access_aggregate_rules": "id",
    "access_aggregate_rule_versions": "rule_id",
}


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0697_access_aggregate_rules.sql").read_text())
    for table in tenant_tables(op.get_bind()):
        if table.name not in _TABLES:
            continue
        for statement in install_statements(table):
            op.execute(statement)
        op.execute(
            f"CREATE POLICY lodge_aggregate_read ON {table.name} AS RESTRICTIVE FOR SELECT "
            "USING (lodge_access_admin_write_allowed(project_id, 'read', project_id::text) "
            "OR lodge_access_admin_write_allowed(project_id, 'aggregates', "
            f"{_TABLES[table.name]}::text))"
            if _TABLES[table.name]
            else f"CREATE POLICY lodge_aggregate_read ON {table.name} AS RESTRICTIVE FOR SELECT "
            "USING (lodge_access_admin_write_allowed(project_id, 'read', project_id::text))"
        )
        op.execute(
            f"CREATE TRIGGER lodge_aggregate_scope_guard BEFORE INSERT OR UPDATE ON {table.name} "
            "FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_access_configuration_scope()"
        )
        key = _TABLES[table.name]
        allowed = (
            f"lodge_access_admin_write_allowed(project_id, 'aggregates', {key}::text)"
            if key is not None
            else "false"
        )
        for event in ("INSERT", "UPDATE", "DELETE"):
            clause = f"WITH CHECK ({allowed})" if event == "INSERT" else f"USING ({allowed})"
            if event == "UPDATE":
                clause += f" WITH CHECK ({allowed})"
            op.execute(
                f"CREATE POLICY lodge_aggregate_{event.lower()} ON {table.name} "
                f"AS RESTRICTIVE FOR {event} {clause}"
            )


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_aggregate_rules)")):
        raise RuntimeError("benchmark approval history must be retained")
    op.execute("DROP TRIGGER lodge_aggregate_disclosure_policy ON projects")
    op.execute("DROP FUNCTION lodge_private.create_aggregate_disclosure_policy()")
    op.execute("DROP FUNCTION lodge_aggregate_source_requirements(uuid,uuid,text,uuid)")
    op.execute(
        "DROP TABLE access_aggregate_rule_versions, access_aggregate_rules, "
        "access_aggregate_disclosure_policies"
    )
    op.execute("DROP FUNCTION lodge_aggregate_version_immutable()")
