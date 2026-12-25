"""add source-defined identifier roles and composite keys

Revision ID: 0228
Revises: 0227
Create Date: 2026-05-30 00:20:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0228"
down_revision: Union[str, None] = "0227"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "identifier_role_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "composite_key_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_resolution_contracts", "composite_key_config")
    op.drop_column("entity_resolution_contracts", "identifier_role_config")
