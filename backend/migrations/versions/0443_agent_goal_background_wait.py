"""Park agent goals on background work instead of polling it.

Revision ID: 0443
Revises: 0442
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0443"
down_revision = "0442"
branch_labels = None
depends_on = None

_TABLE = "conversation_agent_goals"

_OLD_STATUSES = (
    "'active','completion_pending','paused','blocked','usage_limited',"
    "'budget_limited','complete','stopped'"
)
_NEW_STATUSES = (
    "'active','completion_pending','waiting','paused','blocked',"
    "'usage_limited','budget_limited','complete','stopped'"
)
_OLD_UNFINISHED = (
    "status IN ('active','completion_pending','paused','blocked','usage_limited','budget_limited')"
)
_NEW_UNFINISHED = (
    "status IN ('active','completion_pending','waiting','paused','blocked',"
    "'usage_limited','budget_limited')"
)


def _replace_status_rails(*, statuses: str, unfinished: str) -> None:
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
        ["conversation_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text(unfinished),
    )


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column(
            "wait_condition",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(_TABLE, sa.Column("wait_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column("wait_deadline", sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column("wake_notice", sa.Text(), nullable=True))
    _replace_status_rails(statuses=_NEW_STATUSES, unfinished=_NEW_UNFINISHED)
    op.create_check_constraint(
        "ck_conversation_agent_goals_waiting_has_condition",
        _TABLE,
        "status <> 'waiting' OR (wait_condition IS NOT NULL AND wait_deadline IS NOT NULL)",
    )
    op.create_index(
        "ix_conversation_agent_goals_wait",
        _TABLE,
        ["status", "wait_deadline"],
    )


def downgrade() -> None:
    # A parked goal has no meaning on a runtime without the sweep, and the
    # restored check constraint would reject the row. Resume it instead of
    # failing the rollback or, worse, leaving it parked with nothing left
    # that can ever wake it.
    op.execute(
        sa.text(
            "UPDATE conversation_agent_goals "
            "SET status = 'active', "
            "    continuation_not_before = now(), "
            "    progress_message = 'Background wait ended by rollback; goal resumed.' "
            "WHERE status = 'waiting'"
        )
    )
    op.drop_index("ix_conversation_agent_goals_wait", table_name=_TABLE)
    op.drop_constraint("ck_conversation_agent_goals_waiting_has_condition", _TABLE, type_="check")
    _replace_status_rails(statuses=_OLD_STATUSES, unfinished=_OLD_UNFINISHED)
    op.drop_column(_TABLE, "wake_notice")
    op.drop_column(_TABLE, "wait_deadline")
    op.drop_column(_TABLE, "wait_started_at")
    op.drop_column(_TABLE, "wait_condition")
