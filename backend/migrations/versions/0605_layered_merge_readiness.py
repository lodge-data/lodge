"""Layered merge readiness: registry backfill marker and the live-ledger index.

``project_branches.foreign_targets_registered_at`` records when every foreign
target a branch wrote is in the registry (``project_branch_foreign_targets``,
0599). A branch created from now on is registered by the triggers from its
first write, so new rows default to their creation time; existing branches
stay NULL until the backfill runs for them, and a layered merge runs it first.

``ix_project_branch_changes_live`` counts a branch's non-deleted ledger rows
per kind from the index alone, for the ledger parity check the layered merge
runs before it plans (docs/architecture/project-branch-layered-main.md). Built CONCURRENTLY
with a long build wait: on production the build waits out materialization
transactions of 50-100 s, which the 5 s default could not.

Revision ID: 0605
Revises: 0604
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0605"
down_revision = "0604"
branch_labels = None
depends_on = None

_LIVE = "change_type <> 'deleted'"
_INDEX = "ix_project_branch_changes_live"


def upgrade() -> None:
    # One step, retried: project_branches is read by every branch-scoped
    # transaction. The default is set after the column exists so that existing
    # branches stay unregistered.
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE project_branches "
            "ADD COLUMN IF NOT EXISTS foreign_targets_registered_at TIMESTAMPTZ; "
            "ALTER TABLE project_branches "
            "ALTER COLUMN foreign_targets_registered_at SET DEFAULT now()"
        ],
    )
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name="project_branch_changes",
        columns=["branch_id", "resource_kind"],
        where=sa.text(_LIVE),
        expected_fragments=(
            "using btree (branch_id, resource_kind)",
            "where ((change_type)::text <> 'deleted'::text)",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
    op.drop_column("project_branches", "foreign_targets_registered_at")
