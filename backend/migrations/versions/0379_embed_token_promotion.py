"""Add an optional public promotion link to embed tokens.

Revision ID: 0379
Revises: 0378
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0379"
down_revision = "0378"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "asset_embed_tokens",
        sa.Column("promotion_label", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "asset_embed_tokens",
        sa.Column("promotion_url", sa.String(length=2048), nullable=True),
    )
    op.create_check_constraint(
        "ck_asset_embed_tokens_promotion_pair",
        "asset_embed_tokens",
        "(promotion_label IS NULL) = (promotion_url IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_asset_embed_tokens_promotion_pair",
        "asset_embed_tokens",
        type_="check",
    )
    op.drop_column("asset_embed_tokens", "promotion_url")
    op.drop_column("asset_embed_tokens", "promotion_label")
