"""Allow spreadsheet in conversation + snapshot workspace_kind columns.

Revision ID: 0163
Revises: 0162
Create Date: 2026-05-03 21:50:00.000000

PR-D4 added ``"spreadsheet"`` to the ``WorkspaceKind`` literal so
the snapshot endpoint, conversation seed flow, and
``_extract_workspace_pointer`` could route the new kind. The DB
check constraints — created back in PR-K alongside transforms —
still reject any value outside the original six. Without this
migration the snapshot save fires every time the standalone page
mounts, which the user-facing autosave indirectly drives.

Mirrors 0133's pattern: drop the constraint by name, recreate
with the larger allow-list. Idempotent on the existence check so
a half-applied DB doesn't blow up.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0163"
down_revision: Union[str, None] = "0162"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_WITH_SPREADSHEET = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'publication')"
)
_WITHOUT_SPREADSHEET = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'publication')"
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
        _WITH_SPREADSHEET,
    )
    _replace_check(
        "conversations",
        "ck_conversations_current_workspace_kind",
        "current_workspace_kind",
        _WITH_SPREADSHEET,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITH_SPREADSHEET,
    )


def downgrade() -> None:
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        "seeded_workspace_kind",
        _WITHOUT_SPREADSHEET,
    )
    _replace_check(
        "conversations",
        "ck_conversations_current_workspace_kind",
        "current_workspace_kind",
        _WITHOUT_SPREADSHEET,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITHOUT_SPREADSHEET,
    )
