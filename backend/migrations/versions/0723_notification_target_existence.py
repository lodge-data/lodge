"""Existence of a notification's target, answered for its own recipient.

Revision ID: 0723
Revises: 0733
"""

from pathlib import Path

from alembic import op

revision = "0723"
down_revision = "0733"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0723_notification_target_existence.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_notification_targets_exist(uuid[])")
