"""Allow document workspaces in conversation workspace pointers.

Revision ID: 0126
Revises: 0125
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0126"
down_revision = "0125"
branch_labels = None
depends_on = None

_WITH_DOCUMENT_WORKSPACE = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', 'publication')"
)
_WITHOUT_DOCUMENT_WORKSPACE = "('document', 'network', 'qualitative', 'notebook', 'publication')"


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
        _WITH_DOCUMENT_WORKSPACE,
    )
    _replace_check(
        "conversations",
        "ck_conversations_current_workspace_kind",
        "current_workspace_kind",
        _WITH_DOCUMENT_WORKSPACE,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITH_DOCUMENT_WORKSPACE,
    )


def downgrade() -> None:
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        "seeded_workspace_kind",
        _WITHOUT_DOCUMENT_WORKSPACE,
    )
    _replace_check(
        "conversations",
        "ck_conversations_current_workspace_kind",
        "current_workspace_kind",
        _WITHOUT_DOCUMENT_WORKSPACE,
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        "workspace_kind",
        _WITHOUT_DOCUMENT_WORKSPACE,
    )
