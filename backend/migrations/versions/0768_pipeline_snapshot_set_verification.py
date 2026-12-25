"""Verify a run's saved pipeline evidence once instead of once per step.

Reading one run checked every step input and output receipt separately, and
each check walked that receipt's ancestors and admitted every source asset one
query at a time. A run whose output quotes hundreds of entities spent seconds of
database CPU per read, and the run page reads it repeatedly. Asset admission now
takes a set (the single-asset function delegates to it, so both share one body),
and lodge_require_pipeline_snapshots verifies many receipts with each ancestor
and each source checked once. lodge_require_pipeline_snapshot keeps its
signature so API replicas still serving during the rolling deploy keep working.
"""

from pathlib import Path

from alembic import op

revision = "0768"
down_revision = "0767"
branch_labels = None
depends_on = None


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    op.execute((folder / "0768_pipeline_snapshot_set_verification.sql").read_text())
    op.execute("""
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION
                    lodge_require_pipeline_snapshots(uuid,jsonb,text) TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    raise RuntimeError("Saved pipeline evidence verification cannot be reverted in place")
