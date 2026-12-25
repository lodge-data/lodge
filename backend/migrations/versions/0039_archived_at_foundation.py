"""add nullable archived_at column to every asset table

Revision ID: 0039
Revises: 0038
Create Date: 2026-04-18 09:00:00.000000

Adds a nullable ``archived_at`` timestamp column to every project-scoped
asset table. The workspace listing service treats ``archived_at IS NULL``
as the default view; an ``include_archived`` opt-in flag is available for
callers that want to see archived rows too.

Archive is user-driven and reversible: clearing ``archived_at`` restores
the asset. Unlike soft-delete (see ``documents.deleted_at``), no retention
sweep removes archived rows — they stay in the database indefinitely.

Columns are added inside the transaction (metadata-only ALTER, fast);
indexes are built CONCURRENTLY outside the transaction so production
tables with millions of rows do not block writes during the upgrade.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: Union[str, None] = "0038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ASSET_TABLES: tuple[str, ...] = (
    "data_analysis_notebooks",
    "data_tables",
    "documents",
    "entities",
    "network_mappings",
    "network_workspaces",
    "published_datasets",
    "qualitative_workspaces",
)


def _index_name(table: str) -> str:
    return f"ix_{table}_archived_at"


def upgrade() -> None:
    for table in ASSET_TABLES:
        op.add_column(
            table,
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        )

    with op.get_context().autocommit_block():
        for table in ASSET_TABLES:
            op.create_index(
                _index_name(table),
                table,
                ["archived_at"],
                postgresql_concurrently=True,
                if_not_exists=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table in reversed(ASSET_TABLES):
            op.drop_index(
                _index_name(table),
                table_name=table,
                postgresql_concurrently=True,
                if_exists=True,
            )

    for table in reversed(ASSET_TABLES):
        op.drop_column(table, "archived_at")
