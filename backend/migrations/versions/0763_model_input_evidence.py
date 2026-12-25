"""Persist row-derived model input evidence per immutable source and current head."""

from pathlib import Path

from alembic import op

revision = "0763"
down_revision = "0762"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0763_model_input_evidence.sql").read_text())
    op.execute("""
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION lodge_model_input_evidence(text,text,text) TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION IF EXISTS lodge_model_input_evidence(text,text,text);
        DROP FUNCTION IF EXISTS lodge_private.model_run_input_heads(uuid);
        DROP TABLE IF EXISTS lodge_private.model_input_evidence_attempts;
        DROP TABLE IF EXISTS lodge_private.model_input_evidence;
    """)
