"""Keep goal completion non-terminal until the final answer is audited.

Revision ID: 0384
Revises: 0383
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0384"
down_revision = "0383"
branch_labels = None
depends_on = None

_TABLE = "conversation_agent_goals"
_OLD_UNFINISHED = (
    "status IN ("
    "'active','paused','blocked','usage_limited','budget_limited'"
    ")"
)
_NEW_UNFINISHED = (
    "status IN ("
    "'active','completion_pending','paused','blocked',"
    "'usage_limited','budget_limited'"
    ")"
)


def _replace_constraints(*, statuses: str, unfinished: str) -> None:
    op.drop_constraint("ck_conversation_agent_goals_status", _TABLE, type_="check")
    op.drop_index("uq_conversation_agent_goals_unfinished", table_name=_TABLE)
    op.create_check_constraint(
        "ck_conversation_agent_goals_status",
        _TABLE,
        f"status IN ({statuses})",
    )
    op.create_index(
        "uq_conversation_agent_goals_unfinished",
        _TABLE,
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text(unfinished),
    )


def upgrade() -> None:
    _replace_constraints(
        statuses=(
            "'active','completion_pending','paused','blocked','usage_limited',"
            "'budget_limited','complete','stopped'"
        ),
        unfinished=_NEW_UNFINISHED,
    )


def downgrade() -> None:
    # A pending proposal remains unfinished when rolling back to a runtime
    # without the two-phase completion state.
    op.execute(
        sa.text(
            "UPDATE conversation_agent_goals "
            "SET status = 'active', progress_message = "
            "'Completion audit interrupted by rollback; goal remains active.' "
            "WHERE status = 'completion_pending'"
        )
    )
    _replace_constraints(
        statuses=(
            "'active','paused','blocked','usage_limited','budget_limited',"
            "'complete','stopped'"
        ),
        unfinished=_OLD_UNFINISHED,
    )
