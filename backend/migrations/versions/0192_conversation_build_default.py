"""make build mode the default for new conversations

Revision ID: 0192
Revises: 0191
Create Date: 2026-05-14 00:00:00.000000

Existing conversations keep their current mode. This only changes the
application/database default used when a caller does not supply one.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0192"
down_revision: Union[str, None] = "0191"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "conversations",
        "mode",
        existing_type=sa.Text(),
        server_default="build",
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "conversations",
        "mode",
        existing_type=sa.Text(),
        server_default="research",
        existing_nullable=False,
    )
