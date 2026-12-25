"""Allow analysis_workspace in conversation workspace tabs.

Revision ID: 0172
Revises: 0171
Create Date: 2026-05-05 20:35:00.000000

Revision 0170 widened conversation seed and snapshot constraints for
``analysis_workspace`` but missed the new tab table added in 0166. That
left the frontend able to request an analysis tab while Postgres rejected
the insert via ``ck_conversation_workspace_tabs_kind``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0172"
down_revision: Union[str, None] = "0171"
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
    _replace_tab_kind_constraint(_WITH_ANALYSIS)


def downgrade() -> None:
    _replace_tab_kind_constraint(_WITHOUT_ANALYSIS)
