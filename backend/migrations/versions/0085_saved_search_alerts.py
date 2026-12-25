"""saved-search alert state columns

Revision ID: 0085
Revises: 0084
Create Date: 2026-04-25 14:30:00.000000

Adds alert state to ``saved_searches`` so the scheduler can flip a
per-row toggle, replay the search, and remember which asset ids it
has already alerted on.

- ``alert_enabled`` opt-in (default false) — alerts are noisy by
  nature, so a fresh saved search never starts paging the user.
- ``last_seen_asset_ids`` JSONB-stored list of UUIDs the alert
  has already notified on. Diffing the next replay against this
  set is what produces the "new hits" notification payload.
- ``last_alert_at`` is the most recent dispatch tick that fired
  on this row; null = never fired.

Downgrade idempotent for rollback safety.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0085"
down_revision: Union[str, None] = "0084"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade() -> None:
    if not _has_column("saved_searches", "alert_enabled"):
        op.add_column(
            "saved_searches",
            sa.Column(
                "alert_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
    if not _has_column("saved_searches", "last_seen_asset_ids"):
        op.add_column(
            "saved_searches",
            sa.Column(
                "last_seen_asset_ids",
                JSONB,
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )
    if not _has_column("saved_searches", "last_alert_at"):
        op.add_column(
            "saved_searches",
            sa.Column(
                "last_alert_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )


def downgrade() -> None:
    for col in ("last_alert_at", "last_seen_asset_ids", "alert_enabled"):
        if _has_column("saved_searches", col):
            op.drop_column("saved_searches", col)
