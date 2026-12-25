"""Managed Superset datasets for BI workspaces.

Revision ID: 0214
Revises: 0213
Create Date: 2026-05-20 00:30:00.000000

Adds the proper Lodge-side model for BI dashboards:

* store Superset's integer dashboard id separately from the embedded UUID,
* keep an explicit embedded UUID column while preserving the legacy
  ``superset_dashboard_uuid`` name for compatibility,
* bind each BI workspace to many DataTables, with per-binding sync state for
  the Postgres projection table and Superset dataset id.
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0214"
down_revision: Union[str, None] = "0213"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table)


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return column in {c["name"] for c in inspector.get_columns(table)}


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def upgrade() -> None:
    if not _has_column("superset_dashboard_workspaces", "superset_dashboard_id"):
        op.add_column(
            "superset_dashboard_workspaces",
            sa.Column("superset_dashboard_id", sa.Integer(), nullable=True),
        )
        op.create_index(
            "ix_superset_dashboard_workspaces_superset_dashboard_id",
            "superset_dashboard_workspaces",
            ["superset_dashboard_id"],
        )

    if not _has_column("superset_dashboard_workspaces", "superset_embedded_uuid"):
        op.add_column(
            "superset_dashboard_workspaces",
            sa.Column("superset_embedded_uuid", sa.String(length=36), nullable=True),
        )
        op.execute(
            sa.text(
                """
                UPDATE superset_dashboard_workspaces
                SET superset_embedded_uuid = superset_dashboard_uuid
                WHERE superset_embedded_uuid IS NULL
                """
            )
        )
        op.create_index(
            "ix_superset_dashboard_workspaces_superset_embedded_uuid",
            "superset_dashboard_workspaces",
            ["superset_embedded_uuid"],
        )

    if not _has_table("superset_dashboard_workspace_data_tables"):
        op.create_table(
            "superset_dashboard_workspace_data_tables",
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
            sa.Column(
                "workspace_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("superset_dashboard_workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "data_table_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("projection_table_name", sa.String(length=63), nullable=True),
            sa.Column("superset_dataset_id", sa.Integer(), nullable=True),
            sa.Column(
                "source_transaction_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "sync_status",
                sa.String(length=16),
                nullable=False,
                server_default="pending",
            ),
            sa.Column("sync_error", sa.Text(), nullable=True),
            sa.UniqueConstraint(
                "workspace_id",
                "data_table_id",
                name="uq_superset_workspace_data_table",
            ),
            sa.CheckConstraint(
                "sync_status IN ('pending', 'syncing', 'ready', 'error')",
                name="ck_superset_workspace_data_tables_sync_status",
            ),
        )

    for name, column in (
        ("ix_superset_workspace_data_tables_workspace_id", "workspace_id"),
        ("ix_superset_workspace_data_tables_data_table_id", "data_table_id"),
        ("ix_superset_workspace_data_tables_dataset_id", "superset_dataset_id"),
    ):
        if not _index_exists("superset_dashboard_workspace_data_tables", name):
            op.create_index(
                name,
                "superset_dashboard_workspace_data_tables",
                [column],
            )

    _backfill_legacy_bindings()


def _backfill_legacy_bindings() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT id, tenant_id, bound_data_table_id
            FROM superset_dashboard_workspaces
            WHERE bound_data_table_id IS NOT NULL
            """
        )
    ).mappings()
    for row in rows:
        exists = bind.execute(
            sa.text(
                """
                SELECT 1
                FROM superset_dashboard_workspace_data_tables
                WHERE workspace_id = :workspace_id
                  AND data_table_id = :data_table_id
                """
            ),
            {
                "workspace_id": row["id"],
                "data_table_id": row["bound_data_table_id"],
            },
        ).one_or_none()
        if exists is not None:
            continue
        bind.execute(
            sa.text(
                """
                INSERT INTO superset_dashboard_workspace_data_tables (
                    id,
                    created_at,
                    updated_at,
                    tenant_id,
                    workspace_id,
                    data_table_id,
                    sync_status
                )
                VALUES (
                    :id,
                    now(),
                    now(),
                    :tenant_id,
                    :workspace_id,
                    :data_table_id,
                    'pending'
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "tenant_id": row["tenant_id"],
                "workspace_id": row["id"],
                "data_table_id": row["bound_data_table_id"],
            },
        )


def downgrade() -> None:
    if _has_table("superset_dashboard_workspace_data_tables"):
        op.drop_table("superset_dashboard_workspace_data_tables")

    if _has_column("superset_dashboard_workspaces", "superset_embedded_uuid"):
        if _index_exists(
            "superset_dashboard_workspaces",
            "ix_superset_dashboard_workspaces_superset_embedded_uuid",
        ):
            op.drop_index(
                "ix_superset_dashboard_workspaces_superset_embedded_uuid",
                table_name="superset_dashboard_workspaces",
            )
        op.drop_column("superset_dashboard_workspaces", "superset_embedded_uuid")

    if _has_column("superset_dashboard_workspaces", "superset_dashboard_id"):
        if _index_exists(
            "superset_dashboard_workspaces",
            "ix_superset_dashboard_workspaces_superset_dashboard_id",
        ):
            op.drop_index(
                "ix_superset_dashboard_workspaces_superset_dashboard_id",
                table_name="superset_dashboard_workspaces",
            )
        op.drop_column("superset_dashboard_workspaces", "superset_dashboard_id")
