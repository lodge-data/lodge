"""Drop numeric resolution thresholds from entity resolution contracts.

Entity resolution moved from a numeric 2-way scoring model (auto-merge /
review thresholds driving a 3-band cascade) to a categorical 5-outcome model.
The thresholds no longer have any meaning: outcome -> disposition dispatch is
categorical. Drop both columns outright (pre-production, replace-outright).

Revision ID: 0335
Revises: 0334
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0335"
down_revision = "0334"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("entity_resolution_contracts", "auto_merge_threshold")
    op.drop_column("entity_resolution_contracts", "review_threshold")


def downgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "auto_merge_threshold",
            sa.Float(),
            server_default="0.97",
            nullable=False,
        ),
    )
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "review_threshold",
            sa.Float(),
            server_default="0.86",
            nullable=False,
        ),
    )
