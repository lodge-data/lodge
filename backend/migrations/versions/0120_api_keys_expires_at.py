"""api_keys.expires_at

Revision ID: 0120
Revises: 0119
Create Date: 2026-04-28 00:00:00.000000

Adds nullable ``expires_at TIMESTAMPTZ`` to ``api_keys`` for
automatic key expiration. NULL preserves the previous behavior:
keys live until manually revoked. A non-NULL timestamp is the
hard cutoff — the verify path treats ``now() > expires_at`` as
401 (same response shape as a typo'd / revoked / unknown key,
matching the existing anti-presence-oracle posture).

Why a column on ``api_keys`` instead of a separate ``expirations``
table:
  - One row per key. No JOIN on every auth round-trip.
  - The column is opt-in (NULL = never expires) so existing
    rows take the no-change posture without a backfill step.
  - SOC2 / PCI auditors look for "configurable key TTL"; a
    single column they can SELECT against is the cleanest
    evidence surface.

A partial index on ``expires_at`` IS NOT NULL would speed up a
"find expiring keys" admin sweep, but the current verify path
checks the column on every auth call — that's a row-by-row
predicate, not a sweep, so the existing primary-key/key_hash
indexes already cover it. Add the partial index later if an
"expiring soon" admin alert is wired up.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0120"
down_revision: Union[str, None] = "0119"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if _has_column("api_keys", "expires_at"):
        return
    op.add_column(
        "api_keys",
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    if not _has_column("api_keys", "expires_at"):
        return
    op.drop_column("api_keys", "expires_at")
