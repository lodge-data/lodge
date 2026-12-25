"""Persist account-wide notification activity preferences.

Revision ID: 0674
Revises: 0673
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0674"
down_revision = "0673"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE users ADD COLUMN notification_preferences "
            "JSONB NOT NULL DEFAULT '{}'::jsonb"
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(op, ["ALTER TABLE users DROP COLUMN notification_preferences"])
