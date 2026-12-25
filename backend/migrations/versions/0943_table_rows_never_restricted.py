"""Recognize tables whose rows never carried a restriction of their own.

Revision ID: 0943_table_rows_open
Revises: 0942_app_badge_campaign
"""

from pathlib import Path

from alembic import op

revision = "0943_table_rows_open"
down_revision = "0942_app_badge_campaign"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0943_table_rows_never_restricted.sql"


def upgrade() -> None:
    op.execute(_SQL.read_text())


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_table_rows_never_restricted(uuid,uuid[])")
