"""Allow bi_workspace in conversation workspace tabs.

Revision ID: 0213
Revises: 0212
Create Date: 2026-05-19 21:05:00.000000

Adds the BI dashboard workspace kind to conversation workspace tabs.
The backend and standalone frontend route already exist, but
``chatKind: null`` on the frontend registry because the CHECK constraint
on ``conversation_workspace_tabs.kind`` (last widened in 0172) did not
accept ``'bi_workspace'``. This migration extends that CHECK so users
can pin a BI dashboard workspace into a chat-pane tab the same way they
do for analysis, spreadsheet, network, etc.

The constraint is replaced wholesale (drop + recreate) so the new value
sits alongside everything 0172 admitted. Mirrors 0172's idempotency
guard exactly.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0213"
down_revision: Union[str, None] = "0212"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Current CHECK contents reflect the chain 0166 + 0172 (analysis) +
# 0176 (geographic). 0212 widens that set with ``'bi_workspace'``.
_WITH_BI = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'publication', 'bi_workspace')"
)
_WITHOUT_BI = (
    "('document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'publication')"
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


def _replace_tab_kind_constraint(allowed: str) -> None:
    name = "ck_conversation_workspace_tabs_kind"
    if _constraint_exists("conversation_workspace_tabs", name):
        op.drop_constraint(name, "conversation_workspace_tabs", type_="check")
    op.create_check_constraint(
        name,
        "conversation_workspace_tabs",
        f"workspace_kind IN {allowed}",
    )


def upgrade() -> None:
    _replace_tab_kind_constraint(_WITH_BI)


def downgrade() -> None:
    _replace_tab_kind_constraint(_WITHOUT_BI)
