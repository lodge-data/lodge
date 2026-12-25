"""create superset_dashboard_workspaces table

Revision ID: 0210
Revises: 0209
Create Date: 2026-05-19 12:00:00.000000

Lodge-side handle for an embedded Apache Superset dashboard. The row
is thin -- name, project, optional
description, the Superset-side ``dashboard_uuid``, and a JSONB
``state_json`` for the dashboard's ``native_filter_state``. Dashboard
content (charts, layout, datasets) lives in Superset's metadata DB;
this table is just the binding + filter-state buffer.

Idempotent so a re-run on a half-applied DB is a no-op.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0210"
down_revision: Union[str, None] = "0209"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def upgrade() -> None:
    if _has_table("superset_dashboard_workspaces"):
        return
    op.create_table(
        "superset_dashboard_workspaces",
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
        # 36-char canonical UUID string -- preserved verbatim from
        # Superset's emit so any non-canonical input surfaces as a
        # validation error rather than getting silently canonicalised.
        sa.Column(
            "superset_dashboard_uuid",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "state_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_index(
        "ix_superset_dashboard_workspaces_project_id",
        "superset_dashboard_workspaces",
        ["project_id"],
    )
    op.create_index(
        "ix_superset_dashboard_workspaces_tenant_id",
        "superset_dashboard_workspaces",
        ["tenant_id"],
    )
    op.create_index(
        "ix_superset_dashboard_workspaces_superset_dashboard_uuid",
        "superset_dashboard_workspaces",
        ["superset_dashboard_uuid"],
    )
    op.create_index(
        "ix_superset_dashboard_workspaces_name",
        "superset_dashboard_workspaces",
        ["name"],
    )


def downgrade() -> None:
    if _has_table("superset_dashboard_workspaces"):
        op.drop_table("superset_dashboard_workspaces")
