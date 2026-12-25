"""Add managed pipeline workspace kind discriminator.

Revision ID: 0282
Revises: 0281
Create Date: 2026-06-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0306"
down_revision = "0305"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "managed_pipeline_definitions",
        sa.Column("workspace_kind", sa.String(length=64), nullable=True),
    )
    op.create_check_constraint(
        "ck_managed_pipeline_definition_workspace_kind",
        "managed_pipeline_definitions",
        "workspace_kind IS NULL OR workspace_kind IN ('workflow_automation')",
    )
    op.create_index(
        "ix_managed_pipeline_definitions_workspace_kind",
        "managed_pipeline_definitions",
        ["workspace_kind"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_managed_pipeline_definitions_workspace_kind",
        table_name="managed_pipeline_definitions",
    )
    op.drop_constraint(
        "ck_managed_pipeline_definition_workspace_kind",
        "managed_pipeline_definitions",
        type_="check",
    )
    op.drop_column("managed_pipeline_definitions", "workspace_kind")
