"""API scope columns on api_keys and service_accounts (K08).

Adds a ``scopes`` JSONB array column to both ``api_keys`` and
``service_accounts``. Default ``[]`` means programmatic access goes
through the legacy authorize-everything path; opting into the
matrix is per-key (or per-SA-default) and additive.

Cookie/JWT-authenticated requests are NOT restricted by scopes —
the matrix only narrows programmatic access (API keys, service
accounts), where the threat model favors least-privilege over
session ergonomics.

Revision ID: 0149
Revises: 0148
Create Date: 2026-05-02 00:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0149"
down_revision: Union[str, None] = "0148"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column(
            "scopes",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "service_accounts",
        sa.Column(
            "scopes",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("service_accounts", "scopes")
    op.drop_column("api_keys", "scopes")
