"""drop conversations.current_workspace_kind / current_workspace_id

Revision ID: 0171
Revises: 0170
Create Date: 2026-05-05 03:15:00.000000

PR1 (migration 0166) added ``conversation_workspace_tabs`` and
``conversations.active_tab_id`` alongside the legacy single-pointer
``current_workspace_*`` columns. PR2 cuts the frontend over to tabs
and removes the legacy pointer here, with the matching ``/workspace-state``
HTTP endpoint and the ``_extract_workspace_pointer`` helper deleted in
the same change.

Originally numbered 0167, but data_table_files_and_stats
also has a 0167 migration. Both claimed ``down_revision = "0166"``,
splitting the alembic chain into two heads
(``Multiple head revisions are present for 'head'``). Renumbering to
0171 chains this drop after the data_table_files / data_table_pk_columns
/ analysis_workspaces / analysis_workspace_kind sequence
(0167→0168→0169→0170) so alembic sees a single linear history again.

The downgrade path restores the columns + index + check constraint
and backfills from the active tab so a rollback isn't lossy for
single-tab conversations. Multi-tab conversations collapse to active-
tab-only on rollback — that's the only acceptable lossy fallback
because the old schema can't represent multiple tabs.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0171"
down_revision: Union[str, None] = "0170"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Mirrors the eight kinds 0163 allowed in the old check constraint.
# Restored on downgrade so existing workspace pointers re-validate.
_KINDS_SQL = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'publication')"
)


def _column_exists(table: str, column: str) -> bool:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns(table)}
    return column in cols


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    return name in {ix["name"] for ix in sa.inspect(bind).get_indexes(table)}


def _check_constraint_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    return (
        bind.execute(
            sa.text(
                """
                SELECT 1
                FROM information_schema.table_constraints
                WHERE table_name = :table_name
                  AND constraint_name = :constraint_name
                  AND constraint_type = 'CHECK'
                """
            ),
            {"table_name": table, "constraint_name": name},
        ).one_or_none()
        is not None
    )


def upgrade() -> None:
    # Drop the check constraint first; Postgres allows dropping a
    # column that participates in a check, but the explicit drop
    # leaves a cleaner audit trail in psql's \d+ output.
    if _check_constraint_exists("conversations", "ck_conversations_current_workspace_kind"):
        op.drop_constraint(
            "ck_conversations_current_workspace_kind",
            "conversations",
            type_="check",
        )

    # The index was built CONCURRENTLY in 0034; drop it the same way
    # so writes to ``conversations`` aren't blocked while it's removed.
    if _index_exists("conversations", "ix_conversations_current_workspace_id"):
        with op.get_context().autocommit_block():
            op.drop_index(
                "ix_conversations_current_workspace_id",
                table_name="conversations",
                postgresql_concurrently=True,
                if_exists=True,
            )

    if _column_exists("conversations", "current_workspace_id"):
        op.drop_column("conversations", "current_workspace_id")
    if _column_exists("conversations", "current_workspace_kind"):
        op.drop_column("conversations", "current_workspace_kind")


def downgrade() -> None:
    bind = op.get_bind()

    if not _column_exists("conversations", "current_workspace_kind"):
        op.add_column(
            "conversations",
            sa.Column("current_workspace_kind", sa.String(length=32), nullable=True),
        )
    if not _column_exists("conversations", "current_workspace_id"):
        op.add_column(
            "conversations",
            sa.Column("current_workspace_id", sa.Uuid(), nullable=True),
        )

    # Backfill from the active tab so single-tab conversations round-
    # trip cleanly. Multi-tab conversations collapse to active-tab-only
    # since the old schema can't represent multiple workspaces.
    bind.execute(
        sa.text(
            """
            UPDATE conversations c
            SET current_workspace_kind = t.workspace_kind,
                current_workspace_id   = t.workspace_id
            FROM conversation_workspace_tabs t
            WHERE c.active_tab_id = t.id
              AND t.closed_at IS NULL
            """
        )
    )

    if not _check_constraint_exists("conversations", "ck_conversations_current_workspace_kind"):
        op.create_check_constraint(
            "ck_conversations_current_workspace_kind",
            "conversations",
            f"current_workspace_kind IS NULL OR current_workspace_kind IN {_KINDS_SQL}",
        )

    if not _index_exists("conversations", "ix_conversations_current_workspace_id"):
        with op.get_context().autocommit_block():
            op.create_index(
                "ix_conversations_current_workspace_id",
                "conversations",
                ["current_workspace_id"],
                postgresql_concurrently=True,
                if_not_exists=True,
            )
