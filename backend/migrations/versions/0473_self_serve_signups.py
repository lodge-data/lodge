"""Create durable self-serve signup intake and verification state."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0473"
down_revision: Union[str, None] = "0472"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "self_serve_signups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("email_domain", sa.String(length=253), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("company", sa.String(length=256), nullable=False),
        sa.Column("role", sa.String(length=128), nullable=False),
        sa.Column("team_size", sa.String(length=32), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("intended_workflow", sa.Text(), nullable=False),
        sa.Column("referral_source", sa.String(length=128), nullable=True),
        sa.Column("terms_accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_self_serve_signups_email", "self_serve_signups", ["email"], unique=True)
    op.create_index(
        "uq_self_serve_signups_token_hash", "self_serve_signups", ["token_hash"], unique=True
    )
    op.create_index(
        "ix_self_serve_signups_email_domain", "self_serve_signups", ["email_domain"]
    )
    op.create_index("ix_self_serve_signups_expires_at", "self_serve_signups", ["expires_at"])
    op.create_index("ix_self_serve_signups_verified_at", "self_serve_signups", ["verified_at"])
    op.create_index("ix_self_serve_signups_status", "self_serve_signups", ["status"])


def downgrade() -> None:
    op.drop_table("self_serve_signups")
