"""Persistent auth-session record per refresh-token (K07).

One row per logical sign-in (= per refresh-token issuance). Created
on every login / MFA verify / refresh; ``last_seen_at`` is bumped on
every access-token validate, ``revoked_at`` is stamped on logout or
admin force-logout. The pre-existing Redis revocation gate stays in
place; this table is the *visible* counterpart so users can see
"where am I logged in" and admins can audit + force-logout.

The ``refresh_token_hash`` column is the SHA-256 of the refresh
token. We don't persist the token itself — anyone with the hash
can't recover the JWT (it's seeded by the JWT signature; not
preimage-recoverable). The hash is unique-globally because it
indirectly identifies the session.

Revision ID: 0148
Revises: 0147
Create Date: 2026-05-02 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0148"
down_revision: Union[str, None] = "0147"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auth_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "refresh_token_hash",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column("device_label", sa.String(length=128), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        # Which method satisfied the most-recent factor: "password",
        # "totp", "webauthn", "oidc", "saml", "scim". Visible to the
        # user so they can spot a session minted via an unfamiliar path.
        sa.Column("auth_method", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("refresh_token_hash", name="uq_auth_sessions_refresh_token_hash"),
    )
    op.create_index(
        "ix_auth_sessions_user_id_revoked_at",
        "auth_sessions",
        ["user_id", "revoked_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_auth_sessions_user_id_revoked_at", table_name="auth_sessions")
    op.drop_table("auth_sessions")
