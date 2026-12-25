"""asset_embed_tokens

Revision ID: 0113
Revises: 0112
Create Date: 2026-04-28 00:00:00.000000

Polymorphic capability tokens for read-only embedding of an
asset in an external publication / iframe / website.

The token row stores ONLY the SHA-256 hash of the plaintext —
the issue endpoint returns the plaintext exactly once and the
operator pastes it into their CMS / iframe URL. Every redeem
goes through ``hmac.compare_digest`` against the stored hash.
Same threat model as personal API keys: a DB read of
``asset_embed_tokens`` cannot recover the plaintext.

Per-row controls:
  - ``expires_at`` — hard cutoff. NULL = no expiry (admin-issued
    perpetual embeds; rare).
  - ``max_views`` — capacity. NULL = unlimited.
  - ``view_count`` — monotonic counter; revoke takes effect on
    the next redeem after the count crosses ``max_views``.
  - ``revoked_at`` — manual kill switch. Preserves the row for
    audit.

Polymorphic ``(asset_kind, asset_id)`` reference like the rest
of the cross-cutting tables. Tenant-scoped via ``tenant_id``.

NO ownership-of-asset FK — the ``asset_id`` column points at
one of N kind-specific tables, none of which the FK resolver
can discriminate. Service-layer integrity check ensures the
asset still exists at issue time.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0113"
down_revision: Union[str, None] = "0112"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_embed_tokens"):
        return
    op.create_table(
        "asset_embed_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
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
        sa.UniqueConstraint("token_hash", name="uq_asset_embed_tokens_token_hash"),
    )
    op.create_index(
        "ix_asset_embed_tokens_asset",
        "asset_embed_tokens",
        ["asset_kind", "asset_id"],
    )
    op.create_index(
        "ix_asset_embed_tokens_tenant",
        "asset_embed_tokens",
        ["tenant_id"],
    )


def downgrade() -> None:
    if not _has_table("asset_embed_tokens"):
        return
    op.drop_index(
        "ix_asset_embed_tokens_tenant",
        table_name="asset_embed_tokens",
        if_exists=True,
    )
    op.drop_index(
        "ix_asset_embed_tokens_asset",
        table_name="asset_embed_tokens",
        if_exists=True,
    )
    op.drop_table("asset_embed_tokens")
