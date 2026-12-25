"""Confine an API key to an explicit set of projects.

Additive and nullable, so there is no backfill and no table rewrite.
NULL preserves the historical grant, which is what keeps every
already-issued key working. See ``ApiKey.project_ids``.

Revision ID: 0418
Revises: 0417
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0418"
down_revision = "0417"
branch_labels = None
depends_on = None

_TABLE = "api_keys"
_COLUMN = "project_ids"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column(_COLUMN, postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column(_TABLE, _COLUMN)
