"""API-key rotation with overlapping validity (K09).

Adds two columns to ``api_keys``:

- ``successor_id`` (FK to api_keys.id, nullable) — points at the
  newly-minted key. Set on the ROTATED row.
- ``rotation_grace_until`` (TIMESTAMPTZ, nullable) — when the
  rotated row stops admitting requests. The verify path treats a
  row whose grace has expired as revoked, so the auto-cutoff
  doesn't require a sweep to be safe; the sweep is for the
  visible row's ``revoked_at`` stamp + audit emission.

Revision ID: 0150
Revises: 0149
Create Date: 2026-05-02 01:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0150"
down_revision: Union[str, None] = "0149"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column(
            "successor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("api_keys.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "api_keys",
        sa.Column(
            "rotation_grace_until",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_api_keys_rotation_grace_until",
        "api_keys",
        ["rotation_grace_until"],
        postgresql_where=sa.text("rotation_grace_until IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_api_keys_rotation_grace_until", table_name="api_keys")
    op.drop_column("api_keys", "rotation_grace_until")
    op.drop_column("api_keys", "successor_id")
