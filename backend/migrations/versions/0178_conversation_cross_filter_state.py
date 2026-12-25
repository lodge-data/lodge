"""add cross_filter_state JSONB column on conversations.

Revision ID: 0178
Revises: 0177
Create Date: 2026-05-08 17:30:00.000000

Adds cross-workspace cross-filter context through a JSONB
``cross_filter_state`` column on ``conversations`` so
any workspace in the conversation can publish a polygon / row
selection / etc. that other workspaces in the same conversation
read and apply as an additional filter.

The column is nullable + defaults to NULL -- existing rows do
not need backfill, and no workspace today depends on its presence.
The shape is validated at the API layer (see
``backend/api/research/router.py::_validate_cross_filter_state``); the DB
just stores opaque JSON.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0178"
down_revision: Union[str, None] = "0177"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("cross_filter_state", JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversations", "cross_filter_state")
