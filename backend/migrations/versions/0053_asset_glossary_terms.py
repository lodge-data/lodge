"""create asset_glossary_terms table

Revision ID: 0053
Revises: 0052
Create Date: 2026-04-18 21:05:00.000000

Polymorphic (asset_kind, asset_id, term_id) dedup table. See
``backend/models/asset_glossary_term.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0053"
down_revision: Union[str, None] = "0052"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_glossary_terms"):
        return
    op.create_table(
        "asset_glossary_terms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column(
            "term_id",
            sa.Uuid(),
            sa.ForeignKey("glossary_terms.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "uq_asset_term",
        "asset_glossary_terms",
        ["tenant_id", "asset_kind", "asset_id", "term_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_asset_term_asset",
        "asset_glossary_terms",
        ["tenant_id", "asset_kind", "asset_id"],
    )
    op.create_index(
        "ix_asset_term_term",
        "asset_glossary_terms",
        ["term_id"],
    )
    op.create_index(
        "ix_asset_term_tenant_id",
        "asset_glossary_terms",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_asset_term_tenant_id", table_name="asset_glossary_terms")
    op.drop_index("ix_asset_term_term", table_name="asset_glossary_terms")
    op.drop_index("ix_asset_term_asset", table_name="asset_glossary_terms")
    op.drop_index("uq_asset_term", table_name="asset_glossary_terms")
    op.drop_table("asset_glossary_terms")
