"""Rehome conversation state left attached to retired project branches.

Branch retirement is a soft status/archive update, so the conversation-plane
foreign keys' ``ON DELETE SET NULL`` action never runs. Revision 0414 applies
the same transition to existing rows that the branch purge now performs for
new retirements.

Revision ID: 0414
Revises: 0413
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0414"
down_revision = "0413"
branch_labels = None
depends_on = None

_RETIRED_BRANCHES = """
SELECT id
  FROM project_branches
 WHERE status IN ('merged', 'deleted')
    OR archived_at IS NOT NULL
"""


def upgrade() -> None:
    # Clear the pointer before closing its tab. This also repairs conversations
    # that have already moved to another branch but still point at an old tab.
    op.execute(
        sa.text(
            f"""
            UPDATE conversations AS c
               SET active_tab_id = NULL
             WHERE c.project_branch_id IN ({_RETIRED_BRANCHES})
                OR c.active_tab_id IN (
                    SELECT id
                      FROM conversation_workspace_tabs
                     WHERE project_branch_id IN ({_RETIRED_BRANCHES})
                )
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE conversation_workspace_tabs
               SET closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP),
                   project_branch_id = NULL
             WHERE project_branch_id IN ({_RETIRED_BRANCHES})
            """
        )
    )
    for table in ("conversation_agent_goals", "messages", "conversations"):
        op.execute(
            sa.text(
                f"""
                UPDATE {table}
                   SET project_branch_id = NULL
                 WHERE project_branch_id IN ({_RETIRED_BRANCHES})
                """
            )
        )


def downgrade() -> None:
    # Retirement provenance cannot be reconstructed after rows are rehomed.
    pass
