"""Version every remaining input of a cohort source-coverage proof."""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps
from backend.migrations.read_version_triggers import (
    TRUNCATE_FUNCTION,
    drop_statements,
    install_statements,
)
from backend.migrations.summary_integrity_versions import SUMMARY_INTEGRITY_TABLES

revision = "0813"
down_revision = "0812"
branch_labels = None
depends_on = None


def upgrade() -> None:
    statements = install_statements(tables=SUMMARY_INTEGRITY_TABLES, pointers=())
    # Resolve mapped projects independently of the writer's record restrictions.
    statements = [
        s.replace(
            "RETURNS trigger LANGUAGE plpgsql AS $$",
            "RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER "
            "SET search_path = pg_catalog, public, pg_temp AS $$",
        )
        if s.startswith("CREATE OR REPLACE FUNCTION lodge_rcv_data_tables")
        else s
        for s in statements
    ]
    execute_with_lock_retries(op, trigger_steps(statements))


def downgrade() -> None:
    statements = [
        s
        for s in drop_statements(tables=SUMMARY_INTEGRITY_TABLES, pointers=())
        if s != f"DROP FUNCTION IF EXISTS {TRUNCATE_FUNCTION}()"
    ]
    execute_with_lock_retries(op, trigger_steps(statements))
