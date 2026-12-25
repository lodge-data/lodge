"""create geographic_workspaces table + widen workspace-kind allowlists.

Revision ID: 0176
Revises: 0175
Create Date: 2026-05-07 15:00:00.000000

Renumbered from 0175 -> 0176 to chain after
``0175_ingestion_job_connector_project_created_idx``,
which landed in the same alembic-version slot. Both migrations had
``down_revision="0174"`` causing a chain split on main; chaining
geographic after the index migration restores a single head.

A Foundry-style 2D + 3D map workspace bound to project DataTables
via per-layer geometry mappings (paired lat/lon, WKT-in-TEXT, or
GeoJSON-in-TEXT — no schema change to existing data tables is
required). Layer specs live inside ``settings_json``, so the table
itself is shaped exactly like :class:`NetworkWorkspace`.

The migration also widens the three workspace-kind CHECK constraints
to admit ``"geographic"``:

- ``ck_conversations_seeded_workspace_kind``
- ``ck_workspace_snapshots_kind``
- ``ck_conversation_workspace_tabs_kind``

Idempotent on the table existence check + constraint existence
helper so a half-applied DB doesn't blow up.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0176"
down_revision: Union[str, None] = "0175"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_WITH_GEOGRAPHIC = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', 'publication')"
)
_WITHOUT_GEOGRAPHIC = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'publication')"
)


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table)


def _constraint_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            sa.text(
                """
                SELECT 1
                FROM information_schema.table_constraints
                WHERE table_name = :table_name
                  AND constraint_name = :constraint_name
                """
            ),
            {"table_name": table, "constraint_name": name},
        ).one_or_none()
        is not None
    )


def _replace_check(table: str, name: str, column: str, allowed: str, *, nullable: bool) -> None:
    if _constraint_exists(table, name):
        op.drop_constraint(name, table, type_="check")
    expr = f"{column} IS NULL OR {column} IN {allowed}" if nullable else f"{column} IN {allowed}"
    op.create_check_constraint(name, table, expr)


def upgrade() -> None:
    if not _has_table("geographic_workspaces"):
        op.create_table(
            "geographic_workspaces",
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
            sa.Column("name", sa.String(length=256), nullable=False),
            sa.Column("description", sa.Text, nullable=True),
            sa.Column(
                "settings_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )
        op.create_index(
            "ix_geographic_workspaces_project_id",
            "geographic_workspaces",
            ["project_id"],
        )
        op.create_index(
            "ix_geographic_workspaces_tenant_id",
            "geographic_workspaces",
            ["tenant_id"],
        )
        op.create_index(
            "ix_geographic_workspaces_name",
            "geographic_workspaces",
            ["name"],
        )

    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        "seeded_workspace_kind",
        _WITH_GEOGRAPHIC,
        nullable=True,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITH_GEOGRAPHIC,
        nullable=False,
    )
    _replace_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        "workspace_kind",
        _WITH_GEOGRAPHIC,
        nullable=False,
    )


def downgrade() -> None:
    _replace_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        "workspace_kind",
        _WITHOUT_GEOGRAPHIC,
        nullable=False,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITHOUT_GEOGRAPHIC,
        nullable=False,
    )
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        "seeded_workspace_kind",
        _WITHOUT_GEOGRAPHIC,
        nullable=True,
    )

    if _has_table("geographic_workspaces"):
        op.drop_index("ix_geographic_workspaces_name", table_name="geographic_workspaces")
        op.drop_index("ix_geographic_workspaces_tenant_id", table_name="geographic_workspaces")
        op.drop_index("ix_geographic_workspaces_project_id", table_name="geographic_workspaces")
        op.drop_table("geographic_workspaces")
