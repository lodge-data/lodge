"""asset materialization downstream policy

Revision ID: 0199
Revises: 0198
Create Date: 2026-05-18 10:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0199"
down_revision: Union[str, None] = "0198"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "asset_materialization_policies",
        sa.Column("downstream_policy", sa.String(length=32), nullable=True),
    )
    op.create_check_constraint(
        "ck_asset_materialization_policy_downstream_policy",
        "asset_materialization_policies",
        "downstream_policy IS NULL OR downstream_policy IN "
        "('immediate', 'pipeline_deferred', 'manual')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_asset_materialization_policy_downstream_policy",
        "asset_materialization_policies",
        type_="check",
    )
    op.drop_column("asset_materialization_policies", "downstream_policy")
