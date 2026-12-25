"""Cache-aware LLM cost: cached token counts and cached input price.

Providers bill context-cache hits far cheaper than fresh input (Gemini
3.5 Flash: $0.15/1M cached vs $1.50/1M fresh). Two new columns let the
cost path price the cached portion of each call:

- ``llm_models.cached_input_price_per_1m`` (nullable): the cached rate;
  null means "no separate rate", so cached tokens bill at the input rate.
- ``token_usage.cached_input_tokens`` (default 0): the cache-hit subset
  of ``input_tokens`` recorded per call, for auditing and cost recompute.

Both are additive and backfill-free: existing model rows get a null
cached rate (no discount, unchanged cost), existing usage rows get 0
cached tokens (unchanged cost).

Revision ID: 0319
Revises: 0318
"""

import sqlalchemy as sa
from alembic import op

revision = "0319"
down_revision = "0318"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_models",
        sa.Column("cached_input_price_per_1m", sa.Float(), nullable=True),
    )
    op.add_column(
        "token_usage",
        sa.Column(
            "cached_input_tokens",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    # Drop the server default now that existing rows are backfilled to 0;
    # the application always supplies an explicit value going forward.
    op.alter_column("token_usage", "cached_input_tokens", server_default=None)


def downgrade() -> None:
    op.drop_column("token_usage", "cached_input_tokens")
    op.drop_column("llm_models", "cached_input_price_per_1m")
