"""add connector_stream_states table

Revision ID: 0022
Revises: 0021
Create Date: 2026-04-09 21:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "connector_stream_states",
        sa.Column("connector_id", sa.Uuid(), nullable=False),
        sa.Column("stream_name", sa.String(128), nullable=False),
        sa.Column(
            "state_json",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["connector_id"],
            ["connector_configs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("connector_id", "stream_name"),
    )


def downgrade() -> None:
    op.drop_table("connector_stream_states")
