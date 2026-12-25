"""Preserve original model access evidence through checked branch promotion."""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0747"
down_revision = "0746"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0747_model_history_promotion.sql").read_text())
    execute_with_lock_retries(
        op,
        [
            """
        DO $fk$ BEGIN
            IF NOT EXISTS(SELECT 1 FROM pg_constraint
                WHERE conrelid='lodge_private.model_history_promotions'::regclass
                  AND conname='model_history_promotion_project') THEN
                ALTER TABLE lodge_private.model_history_promotions
                  ADD CONSTRAINT model_history_promotion_project FOREIGN KEY(project_id)
                  REFERENCES public.projects(id) ON DELETE CASCADE;
            END IF;
        END $fk$;
    """
        ],
    )
    op.execute("""
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION lodge_promote_model_snapshot(text,text) TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    raise RuntimeError("Original model promotion evidence must be retained")
