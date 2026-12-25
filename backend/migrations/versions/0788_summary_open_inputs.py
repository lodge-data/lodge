"""Provide a fail-closed access probe for shared ontology summary inputs."""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps
from backend.migrations.read_version_triggers import (
    TRUNCATE_FUNCTION,
    drop_statements,
    install_statements,
)
from backend.migrations.summary_input_versions import SUMMARY_INPUT_TABLES

revision = "0788"
down_revision = "0787"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0788_summary_open_inputs.sql"
    op.execute(source.read_text())
    statements = install_statements(tables=SUMMARY_INPUT_TABLES, pointers=())
    # Parent lookups must see the same projects even when the writer is governed.
    statements = [
        s.replace(
            "RETURNS trigger LANGUAGE plpgsql AS $$",
            "RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER "
            "SET search_path = pg_catalog, public, pg_temp AS $$",
        )
        if s.startswith("CREATE OR REPLACE FUNCTION lodge_rcv_entity_")
        else s
        for s in statements
    ]
    execute_with_lock_retries(op, trigger_steps(statements))


def downgrade() -> None:
    statements = [
        s
        for s in drop_statements(tables=SUMMARY_INPUT_TABLES, pointers=())
        if s != f"DROP FUNCTION IF EXISTS {TRUNCATE_FUNCTION}()"
    ]
    execute_with_lock_retries(op, trigger_steps(statements))
    op.execute("DROP FUNCTION lodge_summary_inputs_open(uuid)")
