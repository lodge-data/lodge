"""Usage events are a tenant fact, never a branch's.

Work done on a project branch wrote its ``usage_events`` with the branch label,
so allowances and billing, which read Main, never saw it, and the branch purge
deleted it. The table joins ``UNBRANCHED_PLANE_TABLES``: writes stay on Main
from every checkout and reads are tenant-wide.

Two schema changes back that up, both added NOT VALID so neither scans the
table while holding its lock:

* ``ck_usage_events_unbranched`` refuses a label on any new or updated row.
* The foreign key to ``project_branches`` becomes ON DELETE SET NULL, so a
  branch row deleted in the database hands its legacy usage to Main instead of
  deleting it.

Rows labelled before this revision keep their label until
``backend.scripts.repairs.relabel_unbranched_rows_to_main --apply`` returns them to
Main; it then validates both constraints, without blocking writers.

Revision ID: 0614
Revises: 0613
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0614"
down_revision = "0613"
branch_labels = None
depends_on = None


def _retarget_fk(delete_rule: str) -> str:
    """One idempotent step: drop every key to project_branches, add the new one.

    The existing key's name is read from the catalog: it arrived through a
    column rename, so its name follows the old column.
    """

    return f"""
DO $$
DECLARE name text;
BEGIN
    FOR name IN
        SELECT conname FROM pg_constraint
        WHERE contype = 'f' AND conrelid = 'usage_events'::regclass
          AND confrelid = 'project_branches'::regclass
    LOOP
        EXECUTE format('ALTER TABLE usage_events DROP CONSTRAINT %I', name);
    END LOOP;
    ALTER TABLE usage_events ADD CONSTRAINT usage_events_project_branch_id_fkey
        FOREIGN KEY (project_branch_id) REFERENCES project_branches(id)
        ON DELETE {delete_rule} NOT VALID;
END $$
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _retarget_fk("SET NULL"),
            "ALTER TABLE usage_events DROP CONSTRAINT IF EXISTS ck_usage_events_unbranched",
            "ALTER TABLE usage_events ADD CONSTRAINT ck_usage_events_unbranched "
            "CHECK (project_branch_id IS NULL) NOT VALID",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE usage_events DROP CONSTRAINT IF EXISTS ck_usage_events_unbranched",
            _retarget_fk("CASCADE"),
        ],
    )
