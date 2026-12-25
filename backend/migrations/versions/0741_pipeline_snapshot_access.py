"""Retain authenticated read/export floors on persisted pipeline snapshots."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0741"
down_revision = "0740"
branch_labels = None
depends_on = None

_FOREIGN_KEYS = (
    ("project", "project_id", "projects", "id", " ON DELETE CASCADE"),
    ("run", "run_id", "managed_pipeline_runs", "id", " ON DELETE CASCADE"),
    ("node", "node_id", "managed_pipeline_run_nodes", "id", " ON DELETE CASCADE"),
    ("actor", "actor_id", "users", "id", ""),
    (
        "read",
        "read_tuple,project_id",
        "access_tuples",
        "id,project_id",
        " DEFERRABLE INITIALLY DEFERRED",
    ),
    (
        "export",
        "export_tuple,project_id",
        "access_tuples",
        "id,project_id",
        " DEFERRABLE INITIALLY DEFERRED",
    ),
)


def upgrade() -> None:
    # One durable preparation commits all non-idempotent functions together.
    # Each public FK then takes and releases its own bounded parent-table lock.
    op.execute("""
        CREATE TABLE IF NOT EXISTS lodge_private.pipeline_snapshot_preparation (
            singleton boolean PRIMARY KEY CHECK(singleton),
            prepared_at timestamptz NOT NULL DEFAULT clock_timestamp()
        );
        ALTER TABLE lodge_private.pipeline_snapshot_preparation ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON lodge_private.pipeline_snapshot_preparation FROM PUBLIC;
    """)
    prepared = op.get_bind().scalar(
        text("SELECT EXISTS(SELECT 1 FROM lodge_private.pipeline_snapshot_preparation)")
    )
    if not prepared:
        source = Path(__file__).parents[1] / "sql" / "0741_pipeline_snapshot_access.sql"
        op.execute(source.read_text())
        op.execute("INSERT INTO lodge_private.pipeline_snapshot_preparation VALUES(true)")
    steps = []
    for name, columns, parent, parent_columns, suffix in _FOREIGN_KEYS:
        constraint = f"pipeline_snapshot_{name}_fkey"
        steps.append(f"""
            DO $snapshot_foreign_key$ BEGIN
                IF NOT EXISTS(SELECT 1 FROM pg_constraint
                    WHERE conrelid='lodge_private.pipeline_snapshot_evidence'::regclass
                      AND conname='{constraint}') THEN
                    ALTER TABLE lodge_private.pipeline_snapshot_evidence
                        ADD CONSTRAINT {constraint} FOREIGN KEY({columns})
                        REFERENCES public.{parent}({parent_columns}){suffix};
                END IF;
            END $snapshot_foreign_key$;
        """)
    execute_with_lock_retries(op, steps)


def downgrade() -> None:
    raise RuntimeError("Saved pipeline access evidence cannot be discarded")
