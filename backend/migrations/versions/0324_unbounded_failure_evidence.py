"""Store full persisted failure evidence.

Revision ID: 0324
Revises: 0323
"""

import sqlalchemy as sa
from alembic import op

revision = "0324"
down_revision = "0323"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("webhook_deliveries", "last_error", type_=sa.Text())
    op.alter_column("audit_destinations", "last_error", type_=sa.Text())


def downgrade() -> None:
    op.alter_column("audit_destinations", "last_error", type_=sa.String(length=2048))
    op.alter_column("webhook_deliveries", "last_error", type_=sa.String(length=1024))
