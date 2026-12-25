"""pending_user_invitations table for OIDC pre-approved sign-in

Revision ID: 0087
Revises: 0086
Create Date: 2026-04-25 18:00:00.000000

Adds the ``pending_user_invitations`` table for SSO scoping. When
``EXPISCOR_OIDC_REQUIRE_INVITATION=true`` an
OIDC sign-in is rejected unless the user already exists or has a
matching unconsumed pending invitation.

The table holds the email + role + optional expiry + audit columns
for the inviter and the consuming user. The unique index on
``email`` prevents duplicate pending invitations for the same user.
A consumed invitation is left in place (``consumed_at`` set) for
audit; re-onboarding the same email after deletion requires the
admin to delete the consumed row first.

Downgrade idempotent for rollback safety.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0087"
down_revision: Union[str, None] = "0086"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return name in insp.get_table_names()


def upgrade() -> None:
    if _has_table("pending_user_invitations"):
        return
    op.create_table(
        "pending_user_invitations",
        sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column(
            "is_admin_on_first_login",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "invited_by_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("invited_by_email", sa.String(length=320), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "consumed_by_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_pending_user_invitations_email_unique",
        "pending_user_invitations",
        ["email"],
        unique=True,
    )
    op.create_index(
        "ix_pending_user_invitations_invited_by_user_id",
        "pending_user_invitations",
        ["invited_by_user_id"],
    )
    # Partial index on the actionable rows. Selective forever as the
    # consumed audit history grows. List + OIDC-gate queries both
    # filter ``consumed_at IS NULL``.
    op.create_index(
        "ix_pending_user_invitations_unconsumed",
        "pending_user_invitations",
        ["id"],
        postgresql_where=sa.text("consumed_at IS NULL"),
    )


def downgrade() -> None:
    if not _has_table("pending_user_invitations"):
        return
    op.drop_index(
        "ix_pending_user_invitations_unconsumed",
        table_name="pending_user_invitations",
    )
    op.drop_index(
        "ix_pending_user_invitations_invited_by_user_id",
        table_name="pending_user_invitations",
    )
    op.drop_index(
        "ix_pending_user_invitations_email_unique",
        table_name="pending_user_invitations",
    )
    op.drop_table("pending_user_invitations")
