"""users.tour_seen_at

The product tour used to remember "seen" only in the browser's
localStorage, so every new browser, device or cleared profile started it
again. The account now records when the tour first started on its own.
NULL means never; existing users get NULL and see it once more at most.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0781"
down_revision = "0780"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        ["ALTER TABLE users ADD COLUMN IF NOT EXISTS tour_seen_at TIMESTAMP WITH TIME ZONE"],
    )


def downgrade() -> None:
    execute_with_lock_retries(op, ["ALTER TABLE users DROP COLUMN IF EXISTS tour_seen_at"])
