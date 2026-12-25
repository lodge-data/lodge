"""Durable, cancellable benchmark approval and publication requests."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0711"
down_revision = "0710"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0711_access_aggregate_jobs.sql").read_text())
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "access_aggregate_jobs"
    )
    for statement in install_statements(table):
        op.execute(statement)
    allowed = "lodge_access_admin_write_allowed(project_id,'aggregates',rule_id::text)"
    op.execute(
        "CREATE POLICY lodge_aggregate_job_read ON access_aggregate_jobs AS RESTRICTIVE "
        "FOR SELECT USING (lodge_access_admin_write_allowed(project_id,'read',project_id::text) "
        f"OR {allowed})"
    )
    op.execute(
        "CREATE POLICY lodge_aggregate_job_insert ON access_aggregate_jobs AS RESTRICTIVE "
        f"FOR INSERT WITH CHECK ({allowed} AND status='queued' AND lease_token IS NULL "
        "AND requested_by::text = nullif(current_setting('lodge.principal_id',true),''))"
    )
    op.execute(
        "CREATE POLICY lodge_aggregate_job_update ON access_aggregate_jobs AS RESTRICTIVE "
        f"FOR UPDATE USING ({allowed}) WITH CHECK ({allowed})"
    )
    op.execute(
        "CREATE POLICY lodge_aggregate_job_delete ON access_aggregate_jobs AS RESTRICTIVE "
        "FOR DELETE USING (false)"
    )


def downgrade() -> None:
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_aggregate_jobs)")):
        raise RuntimeError("Benchmark execution evidence must be retained")
    op.execute("DROP TABLE lodge_private.access_aggregate_job_evidence, access_aggregate_jobs")
    op.execute("DROP FUNCTION lodge_private.validate_aggregate_job()")
