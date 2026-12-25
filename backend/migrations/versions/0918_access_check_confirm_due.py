"""When a persona check problem seen once is due to be confirmed.

A problem a persona check finds for the first time is held until a check
minutes later still finds it. ``confirm_due_at`` is when the earliest held
problem is due, or NULL when none is held, so the governance worker finds
projects to check again from one indexed-width column instead of reading
every project's check result.

Revision ID: 0918_access_check_confirm_due
Revises: 0917_principal_input_people
"""

import sqlalchemy as sa
from alembic import op

revision = "0918_access_check_confirm_due"
down_revision = "0917_principal_input_people"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "access_check_states",
        sa.Column("confirm_due_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("access_check_states", "confirm_due_at")
