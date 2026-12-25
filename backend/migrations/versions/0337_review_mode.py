"""Add the review_mode gate to entity resolution contracts.

Companion to the auto_apply_confidence gate (0336). When M3's confidence in a
decisive outcome is below the gate, ``review_mode`` decides where that pair goes:
``manual`` routes it to the human review queue; ``llm`` escalates it per-pair to the
LLM judge, whose outcome then applies. Default ``manual`` preserves review-by-human.

Revision ID: 0337
Revises: 0336
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0337"
down_revision = "0336"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "review_mode",
            sa.Text(),
            server_default="manual",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_resolution_contracts", "review_mode")
