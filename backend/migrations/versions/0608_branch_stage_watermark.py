"""Stage all as one branch write: change sequence, unstage epoch and watermark.

Staging flipped ``staged`` on every change row, a non-HOT update of a table
with a dozen indexes: tens of thousands of changes took many minutes.
Now (``backend/modules/project_branches/stage_state.py``):

- ``project_branch_changes.change_seq`` is drawn from
  ``project_branch_change_seq`` by every write to a change, and
  ``stage_epoch`` records the branch epoch in which a change was explicitly
  unstaged;
- ``project_branches.stage_epoch``, ``stage_watermark`` and ``stage_all_at``
  hold stage all: a change is staged when it is explicitly staged, or when the
  watermark covers its sequence and it qualifies.

No table rewrite. ``change_seq`` is added without a default and the sequence
default is attached afterwards, so it applies only to new rows; existing rows
keep NULL (read as 0, below every watermark). ``project_branches.stage_epoch``
has a constant default, which PostgreSQL stores in the catalog. Each ALTER is a
catalog change under a brief ACCESS EXCLUSIVE lock, run as its own retried
transaction (``lock_retry``): materializations hold these tables for minutes.
Rows staged before keep ``staged = true`` and read as explicitly staged.

``ix_project_branch_changes_listing`` (branch, kind, name, id) serves the
change listing's order, which no longer leads with the per-row staged flag. It
replaces ``ix_project_branch_changes_page``; ``ix_project_branch_changes_pending``
served only the per-row stage run. Both are dropped once the listing index is
valid, which spares every ledger write two index entries. Built and dropped
CONCURRENTLY; the build waits out long transactions.

Revision ID: 0608
Revises: 0607
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0608"
down_revision = "0607"
branch_labels = None
depends_on = None

_CHANGES = "project_branch_changes"


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "CREATE SEQUENCE IF NOT EXISTS project_branch_change_seq",
            f"ALTER TABLE {_CHANGES} ADD COLUMN IF NOT EXISTS change_seq BIGINT; "
            f"ALTER TABLE {_CHANGES} "
            "ALTER COLUMN change_seq SET DEFAULT nextval('project_branch_change_seq')",
            f"ALTER TABLE {_CHANGES} ADD COLUMN IF NOT EXISTS stage_epoch INTEGER",
            "ALTER TABLE project_branches "
            "ADD COLUMN IF NOT EXISTS stage_epoch INTEGER NOT NULL DEFAULT 0, "
            "ADD COLUMN IF NOT EXISTS stage_watermark BIGINT, "
            "ADD COLUMN IF NOT EXISTS stage_all_at TIMESTAMPTZ",
        ],
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_listing",
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name=_CHANGES,
        columns=["branch_id", "resource_kind", "display_name", "id"],
        expected_fragments=("using btree (branch_id, resource_kind, display_name, id)",),
    )
    drop_index_concurrently(op, "ix_project_branch_changes_page")
    drop_index_concurrently(op, "ix_project_branch_changes_pending")


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_page",
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name=_CHANGES,
        columns=["branch_id", "staged", "resource_kind", "display_name", "id"],
        expected_fragments=("(branch_id, staged, resource_kind, display_name, id)",),
    )
    ensure_index_concurrently(
        op,
        index_name="ix_project_branch_changes_pending",
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name=_CHANGES,
        columns=["branch_id", "staged", "id"],
        where=sa.text("after_fingerprint IS DISTINCT FROM committed_fingerprint"),
        expected_fragments=("(branch_id, staged, id)",),
    )
    drop_index_concurrently(op, "ix_project_branch_changes_listing")
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE project_branches DROP COLUMN IF EXISTS stage_all_at, "
            "DROP COLUMN IF EXISTS stage_watermark, DROP COLUMN IF EXISTS stage_epoch",
            f"ALTER TABLE {_CHANGES} DROP COLUMN IF EXISTS stage_epoch, "
            "DROP COLUMN IF EXISTS change_seq",
            "DROP SEQUENCE IF EXISTS project_branch_change_seq",
        ],
    )
