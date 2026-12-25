"""transform operation kind

Revision ID: 0195
Revises: 0194
Create Date: 2026-05-17 15:55:00.000000

Adds a semantic operation discriminator to transforms. The existing
``kind`` column remains the executor/runtime (sql, python, notebook);
``operation_kind`` says what product operation the transform represents
so code, geocoding, web enrichment, and network mapping stay in one
Transform model.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0195"
down_revision: Union[str, None] = "0194"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "transforms",
        sa.Column(
            "operation_kind",
            sa.String(length=64),
            server_default="code",
            nullable=False,
        ),
    )
    op.add_column(
        "transforms",
        sa.Column(
            "operation_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_transform_operation_kind",
        "transforms",
        "operation_kind IN ('code', 'geocoding', 'web_enrichment', 'network_mapping')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transform_operation_kind", "transforms", type_="check")
    op.drop_column("transforms", "operation_config")
    op.drop_column("transforms", "operation_kind")
