"""Record the world time represented by each site-model revision.

Revision ID: 0476
Revises: 0475
Create Date: 2026-08-25 21:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0476"
down_revision: Union[str, None] = "0475"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "site_model_versions",
        sa.Column(
            "observed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=True,
        ),
    )
    op.execute(
        "UPDATE site_model_versions SET observed_at = created_at "
        "WHERE observed_at IS NULL"
    )
    op.alter_column("site_model_versions", "observed_at", nullable=False)
    op.create_index(
        "ix_site_model_facility_observed",
        "site_model_versions",
        ["project_id", "facility_entity_id", "observed_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_site_model_facility_observed", table_name="site_model_versions")
    op.drop_column("site_model_versions", "observed_at")
