"""Durable conversation goals for autonomous agent work."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import CheckConstraint, Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

AGENT_GOAL_STATUSES = (
    "active",
    "completion_pending",
    # Parked until an external job the agent started reaches a terminal
    # state, or until ``wait_deadline`` passes. Deliberately absent from
    # the scheduler's claim query: a parked goal is not redriven on the
    # heartbeat, which is the whole point of the state. The matcher in
    # ``backend.core.agent.goal_wait`` is the only path back to active,
    # and it always has one -- the awaited event or the deadline.
    "waiting",
    "paused",
    "blocked",
    "usage_limited",
    "budget_limited",
    "complete",
    "stopped",
)

# Statuses that hold the conversation's single unfinished-goal slot. Kept
# beside the model because the partial unique index and the check
# constraint below must agree with it exactly.
UNFINISHED_AGENT_GOAL_STATUSES = (
    "active",
    "completion_pending",
    "waiting",
    "paused",
    "blocked",
    "usage_limited",
    "budget_limited",
)


class ConversationAgentGoal(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """One durable objective in a conversation's append-only goal history.

    A conversation owns at most one unfinished goal, matching Codex
    thread-goal semantics. Terminal rows remain immutable history when the
    operator starts another objective.
    """

    __tablename__ = "conversation_agent_goals"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'active','completion_pending','waiting','paused','blocked',"
            "'usage_limited','budget_limited','complete','stopped'"
            ")",
            name="ck_conversation_agent_goals_status",
        ),
        CheckConstraint(
            # A waiting goal must carry both what it waits for and when the
            # wait expires. Without the deadline a lost event strands the
            # goal forever, which is the failure mode 'blocked' already has.
            "status <> 'waiting' OR (wait_condition IS NOT NULL AND wait_deadline IS NOT NULL)",
            name="ck_conversation_agent_goals_waiting_has_condition",
        ),
        CheckConstraint(
            "token_budget IS NULL OR token_budget > 0",
            name="ck_conversation_agent_goals_positive_budget",
        ),
        CheckConstraint(
            "tokens_used >= 0 AND time_used_seconds >= 0",
            name="ck_conversation_agent_goals_nonnegative_usage",
        ),
        CheckConstraint(
            "blocker_turn_count >= 0 AND continuation_count >= 0",
            name="ck_conversation_agent_goals_nonnegative_counts",
        ),
        Index(
            "ix_conversation_agent_goals_recovery",
            "status",
            "continuation_not_before",
        ),
        Index(
            "ix_conversation_agent_goals_wait",
            "status",
            "wait_deadline",
        ),
        Index(
            "uq_conversation_agent_goals_unfinished",
            "conversation_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text(
                "status IN ("
                "'active','completion_pending','waiting','paused','blocked',"
                "'usage_limited','budget_limited'"
                ")"
            ),
        ),
    )

    conversation_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    objective: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(default="active", max_length=32, index=True)
    token_budget: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    tokens_used: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    time_used_seconds: int = Field(
        default=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    continuation_count: int = Field(default=0)
    continuation_not_before: Optional[datetime] = Field(default=None, index=True)
    produced_artifacts: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    # What this goal is parked on, when it parked, and when the park
    # expires. ``continuation_not_before`` cannot express a long wait: the
    # usage-accounting heartbeat overwrites it with now+2min on every
    # accounted turn, so a wait encoded there would evaporate.
    #
    # ``wait_condition`` is deliberately a document rather than columns:
    # {"kind", "subject_id", "event_verbs", "label", "note"}. Waiting on a
    # different kind of background job is a new entry in
    # ``backend.core.agent.goal_wait.WAIT_KINDS``, not a migration.
    wait_condition: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # Explicitly timezone-aware, unlike the older plain-``Field`` datetimes
    # on this table: the sweep compares these in Python, and a naive value
    # read back from a metadata-created table would raise on comparison
    # with an aware ``utcnow()``.
    wait_started_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    wait_deadline: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # Why the goal woke, written by the matcher and delivered into the
    # resumed model context. Cleared once the resumed run accounts usage,
    # so a later continuation does not re-read a stale wake as news.
    wake_notice: Optional[str] = Field(default=None, sa_column=Column(Text))
    progress_message: Optional[str] = Field(default=None, sa_column=Column(Text))
    terminal_reason: Optional[str] = Field(default=None, sa_column=Column(Text))
    blocker_signature: Optional[str] = Field(default=None, max_length=64)
    blocker_turn_count: int = Field(default=0)
    blocker_last_turn_key: Optional[str] = Field(default=None, max_length=128)
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            # SET NULL, not CASCADE: a conversation belongs to the person, not
            # to whichever branch was checked out when they opened it. Deleting a
            # branch used to delete the transcript with it, defeating the
            # CONVERSATION_PLANE_TABLES exclusion the purge honours (see 0404).
            ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    completed_at: Optional[datetime] = Field(default=None)
    blocked_at: Optional[datetime] = Field(default=None)
    stopped_at: Optional[datetime] = Field(default=None)


__all__ = [
    "AGENT_GOAL_STATUSES",
    "UNFINISHED_AGENT_GOAL_STATUSES",
    "ConversationAgentGoal",
]
