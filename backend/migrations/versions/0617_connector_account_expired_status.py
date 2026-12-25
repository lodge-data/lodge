"""Allow expired connector account credentials to be represented durably.

Revision ID: 0617
Revises: 0616
"""

from __future__ import annotations

from alembic import op

revision = "0617"
down_revision = "0616"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("connector_accounts_status_check", "connector_accounts", type_="check")
    op.create_check_constraint(
        "connector_accounts_status_check",
        "connector_accounts",
        "status IN ('pending', 'configuring', 'active', 'expired', 'revoked')",
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM connector_accounts WHERE status = 'expired') THEN "
        "RAISE EXCEPTION 'expired connector accounts must be resolved before downgrade'; "
        "END IF; END $$"
    )
    op.drop_constraint("connector_accounts_status_check", "connector_accounts", type_="check")
    op.create_check_constraint(
        "connector_accounts_status_check",
        "connector_accounts",
        "status IN ('pending', 'configuring', 'active', 'revoked')",
    )
