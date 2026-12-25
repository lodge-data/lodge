"""Allow analysis_workspace in conversation + snapshot workspace_kind columns.

Revision ID: 0170
Revises: 0169
Create Date: 2026-05-04 21:20:00.000000

Allows the snapshot/conversation registry to accept
``"analysis_workspace"`` so the standalone Perspective embed can push a
snapshot pointer on mount and chats can route through the existing
seeded-workspace flow.

Mirrors 0163's pattern (spreadsheet) and 0133's pattern (transform):
drop the check constraint by name, recreate with the larger allow-
list. Idempotent on the existence check so a half-applied DB doesn't
blow up.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0170"
down_revision: Union[str, None] = "0169"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_WITH_ANALYSIS = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'publication')"
)
_WITHOUT_ANALYSIS = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'publication')"
)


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


def _replace_check(table: str, name: str, column: str, allowed: str) -> None:
    if _constraint_exists(table, name):
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(
        name,
        table,
        f"{column} IS NULL OR {column} IN {allowed}",
    )


def upgrade() -> None:
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        "seeded_workspace_kind",
        _WITH_ANALYSIS,
    )
    _replace_check(
        "conversations",
        "ck_conversations_current_workspace_kind",
        "current_workspace_kind",
        _WITH_ANALYSIS,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITH_ANALYSIS,
    )


def downgrade() -> None:
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        "seeded_workspace_kind",
        _WITHOUT_ANALYSIS,
    )
    _replace_check(
        "conversations",
        "ck_conversations_current_workspace_kind",
        "current_workspace_kind",
        _WITHOUT_ANALYSIS,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITHOUT_ANALYSIS,
    )
