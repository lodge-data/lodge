"""Let an operator pause automatic re-runs of one tabular ontology mapping.

A mapping whose run keeps failing with a transient error was re-queued by the
freshness sweep, by every source sync, and by automatic repair, and each retry
held the single shared materialization slot. ``automatic_refresh_paused_at``
and ``automatic_refresh_paused_by`` record the operator's pause; while set, only
a manual materialization runs. Both columns are nullable with no default, so
adding them is a catalog-only change. Deleting the user who paused a mapping
keeps the pause and clears ``automatic_refresh_paused_by``.

Revision ID: 0865_mapping_refresh_pause
Revises: 0864_rel_evidence_autovacuum
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0865_mapping_refresh_pause"
down_revision = "0864_rel_evidence_autovacuum"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE tabular_ontology_mappings "
            "ADD COLUMN IF NOT EXISTS automatic_refresh_paused_at timestamp, "
            "ADD COLUMN IF NOT EXISTS automatic_refresh_paused_by uuid "
            "REFERENCES users(id) ON DELETE SET NULL",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE tabular_ontology_mappings "
            "DROP COLUMN IF EXISTS automatic_refresh_paused_by, "
            "DROP COLUMN IF EXISTS automatic_refresh_paused_at",
        ],
    )
