"""entity type summary card

Revision ID: 0494
Revises: 0493
Create Date: 2026-08-28 00:00:00.000000

Adds the per-type node summary card template. ``{}`` means the built-in
curated card; the shape is the one the network pane's card parser accepts
(title_property, fields, image, stats, links). server_default on the column,
not only in the ORM: COPY-based writers omit unlisted columns and would
otherwise hit the NOT NULL.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0494"
down_revision: Union[str, None] = "0493"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "entity_type_definitions",
        sa.Column("summary_card", JSONB, nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("entity_type_definitions", "summary_card")
