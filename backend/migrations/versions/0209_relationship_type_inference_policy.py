"""relationship type inference policy

Revision ID: 0209
Revises: 0208
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0209"
down_revision: Union[str, None] = "0208"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "relationship_type_definitions",
        sa.Column(
            "inference_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "relationship_type_definitions",
        sa.Column(
            "inference_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.create_index(
        "ix_relationship_type_def_inference",
        "relationship_type_definitions",
        ["tenant_id", "inference_enabled", "deprecated_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_relationship_type_def_inference",
        table_name="relationship_type_definitions",
    )
    op.drop_column("relationship_type_definitions", "inference_policy")
    op.drop_column("relationship_type_definitions", "inference_enabled")
