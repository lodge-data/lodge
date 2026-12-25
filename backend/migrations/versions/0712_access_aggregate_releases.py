"""Audience-governed benchmark results and immutable private disclosure history."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0712"
down_revision = "0711"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        (Path(__file__).parents[1] / "sql" / "0712_access_aggregate_releases.sql").read_text()
    )
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "access_aggregate_releases"
    )
    for statement in install_statements(table):
        op.execute(statement)
    op.execute(
        "CREATE POLICY lodge_aggregate_release_read ON access_aggregate_releases AS RESTRICTIVE "
        "FOR SELECT USING (lodge_aggregate_release_current(id))"
    )
    for operation in ("INSERT", "UPDATE", "DELETE"):
        check = "WITH CHECK (false)" if operation == "INSERT" else "USING (false)"
        op.execute(
            f"CREATE POLICY lodge_aggregate_release_{operation.lower()} "
            "ON access_aggregate_releases "
            f"AS RESTRICTIVE FOR {operation} {check}"
        )


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_aggregate_releases)")):
        raise RuntimeError("Benchmark disclosure evidence must be retained")
    op.execute("DROP FUNCTION lodge_aggregate_release_current(uuid)")
    op.execute("DROP FUNCTION lodge_private.aggregate_manifest_current(uuid,jsonb)")
    op.execute("DROP FUNCTION lodge_private.aggregate_authority_inputs(uuid,uuid)")
    op.execute(
        "DROP TABLE lodge_private.access_aggregate_disclosures, "
        "lodge_private.access_aggregate_disclosure_keys, access_aggregate_releases"
    )
    op.execute("DROP FUNCTION lodge_private.aggregate_history_immutable()")
