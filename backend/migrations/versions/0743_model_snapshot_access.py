"""Retain exact input requirements before model staging and stored disclosure."""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0743"
down_revision = "0742"
branch_labels = None
depends_on = None


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    op.execute((folder / "0743_model_snapshot_state.sql").read_text())
    op.execute((folder / "0743_model_snapshot_commands.sql").read_text())
    execute_with_lock_retries(
        op,
        [
            """
        DO $fk$ BEGIN
            IF NOT EXISTS(SELECT 1 FROM pg_constraint
                WHERE conrelid='lodge_private.model_snapshot_receipts'::regclass
                  AND conname='model_snapshot_project') THEN
                ALTER TABLE lodge_private.model_snapshot_receipts
                  ADD CONSTRAINT model_snapshot_project FOREIGN KEY(project_id)
                  REFERENCES public.projects(id) ON DELETE CASCADE;
            END IF;
        END $fk$;
    """
        ],
    )
    op.execute("""
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION lodge_model_snapshot_command(text,text,text) TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    raise RuntimeError("Original model input access evidence must be retained")
