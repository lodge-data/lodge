"""Fingerprint snapshot transactions so an identical re-commit keeps the head.

Nullable with no default, so the column add is metadata-only; the lock retry
keeps a busy ``data_table_transactions`` from queueing readers behind it.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0777"
down_revision = "0776"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE data_table_transactions "
            "ADD COLUMN IF NOT EXISTS content_fingerprint varchar(64)"
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        ["ALTER TABLE data_table_transactions DROP COLUMN IF EXISTS content_fingerprint"],
    )
