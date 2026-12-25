"""create spreadsheet_workspaces

Revision ID: 0162
Revises: 0161
Create Date: 2026-05-03 23:30:00.000000

Registry skeleton for the SpreadsheetWorkspace asset kind.
Mirrors the qualitative_workspaces / data_analysis_notebooks
schema shape so versioning + restore + agent tools fall out via
the registry-driven contract.

Idempotent ``_has_table`` guard so a re-run on a half-applied DB
is a no-op rather than a duplicate-table error.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0162"
down_revision: Union[str, None] = "0161"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def upgrade() -> None:
    if not _has_table("spreadsheet_workspaces"):
        op.create_table(
            "spreadsheet_workspaces",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=512), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column(
                "data_source_kind",
                sa.String(length=16),
                nullable=False,
                server_default="blank",
            ),
            sa.Column(
                "data_source_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_tables.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "state_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )
        op.create_index(
            "ix_spreadsheet_workspaces_project_id",
            "spreadsheet_workspaces",
            ["project_id"],
        )
        op.create_index(
            "ix_spreadsheet_workspaces_name",
            "spreadsheet_workspaces",
            ["name"],
        )
        op.create_index(
            "ix_spreadsheet_workspaces_data_source_id",
            "spreadsheet_workspaces",
            ["data_source_id"],
        )
        op.create_index(
            "ix_spreadsheet_workspaces_tenant_id",
            "spreadsheet_workspaces",
            ["tenant_id"],
        )
        op.create_index(
            "ix_spreadsheet_workspaces_archived_at",
            "spreadsheet_workspaces",
            ["archived_at"],
        )


def downgrade() -> None:
    if _has_table("spreadsheet_workspaces"):
        op.drop_table("spreadsheet_workspaces")
