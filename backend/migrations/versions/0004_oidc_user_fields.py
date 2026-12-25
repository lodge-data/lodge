"""add auth_provider and external_id to users, make hashed_password nullable

Revision ID: 0004
Revises: 0003
Create Date: 2026-04-03 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("auth_provider", sa.String(32), nullable=False, server_default="local"),
    )
    op.add_column(
        "users",
        sa.Column("external_id", sa.String(512), nullable=True),
    )
    op.create_index("ix_users_external_id", "users", ["external_id"])
    op.create_unique_constraint(
        "uq_users_provider_external_id", "users", ["auth_provider", "external_id"]
    )

    # Make hashed_password nullable (OIDC users don't have one)
    op.alter_column("users", "hashed_password", existing_type=sa.String(512), nullable=True)


def downgrade() -> None:
    op.alter_column("users", "hashed_password", existing_type=sa.String(512), nullable=False)
    op.drop_constraint("uq_users_provider_external_id", "users", type_="unique")
    op.drop_index("ix_users_external_id", table_name="users")
    op.drop_column("users", "external_id")
    op.drop_column("users", "auth_provider")
