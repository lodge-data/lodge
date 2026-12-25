"""create analysis_workspaces table

Revision ID: 0169
Revises: 0168
Create Date: 2026-05-04 19:00:00.000000

Phase L.1 of the tabular plan: Perspective-backed analysis workspace
that mirrors SpreadsheetWorkspace's shape. Each workspace optionally
binds to a DataTable; when bound, the frontend mounts the
``<perspective-viewer>`` over the bound DataTable's Arrow data and
autosaves the viewer's filter / pivot / aggregate / chart config to
``state_json``.

Modeled directly on ``spreadsheet_workspaces`` (migration 0162) so
the workspace registry contract gives us versioning + restore + agent
slots for free.

Idempotent so a re-run on a half-applied DB is a no-op.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0169"
down_revision: Union[str, None] = "0168"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def upgrade() -> None:
    if _has_table("analysis_workspaces"):
        return
    op.create_table(
        "analysis_workspaces",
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
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        "ix_analysis_workspaces_project_id",
        "analysis_workspaces",
        ["project_id"],
    )
    op.create_index(
        "ix_analysis_workspaces_tenant_id",
        "analysis_workspaces",
        ["tenant_id"],
    )
    op.create_index(
        "ix_analysis_workspaces_data_source_id",
        "analysis_workspaces",
        ["data_source_id"],
    )
    op.create_index(
        "ix_analysis_workspaces_name",
        "analysis_workspaces",
        ["name"],
    )


def downgrade() -> None:
    if _has_table("analysis_workspaces"):
        op.drop_table("analysis_workspaces")
