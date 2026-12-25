"""asset_share_links

Revision ID: 0114
Revises: 0113
Create Date: 2026-04-28 00:00:00.000000

Polymorphic capability tokens for sharing a single asset with
an external collaborator who isn't on the platform. Reuses the
embed-token shape with these differences:

  - Token plaintext prefix is ``"exsh_"`` (vs ``"exemb_"``)
    so an operator who greps a leaked token can tell at a
    glance which capability namespace it belongs to.
  - Optional ``password_hash`` (bcrypt) — when present, the
    redeem path requires the password in addition to the
    token. Wrong password → 401 (lets the user retry); every
    other failure → 404 (anti-enumeration).
  - Asset-kind allowlist is broader than embeds. Share-links surface
    ``published_dataset`` + ``document`` + ``datatable`` —
    all kinds whose read-only payload is safe to render to a
    one-time external collaborator).

Same threat model as embed tokens: the DB stores SHA-256 hash of
the plaintext, plaintext is shown ONCE at issue time, verify
uses ``hmac.compare_digest``. The password is independently
bcrypt-hashed; bcrypt's built-in salt + cost factor handles
the brute-force budget.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0114"
down_revision: Union[str, None] = "0113"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_share_links"):
        return
    op.create_table(
        "asset_share_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=128), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("max_views", sa.Integer(), nullable=True),
        sa.Column(
            "view_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_asset_share_links_token_hash"),
    )
    op.create_index(
        "ix_asset_share_links_asset",
        "asset_share_links",
        ["asset_kind", "asset_id"],
    )
    op.create_index(
        "ix_asset_share_links_tenant",
        "asset_share_links",
        ["tenant_id"],
    )


def downgrade() -> None:
    if not _has_table("asset_share_links"):
        return
    op.drop_index(
        "ix_asset_share_links_tenant",
        table_name="asset_share_links",
        if_exists=True,
    )
    op.drop_index(
        "ix_asset_share_links_asset",
        table_name="asset_share_links",
        if_exists=True,
    )
    op.drop_table("asset_share_links")
