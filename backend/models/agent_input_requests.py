"""Decision cards: the questions an agent puts to a person.

An agent that needs a human (pick an option, confirm a mapping, connect a
source, invite a teammate) records one row here instead of guessing or
asking for secrets in chat. The person answers it in Lodge; the answer is
published as ``agent.input_answered`` so a parked agent run wakes up with
it.

A card belongs to the person and the project, not to a checkout: it is in
``UNBRANCHED_PLANE_TABLES``. An agent working on a branch still asks the
person, and the person answers from whatever they have checked out. The
``project_branch_id`` column exists only because that plane's contract
requires the column with a NULL-only check; no row ever carries a label.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

INPUT_REQUEST_KINDS = ("choose", "confirm", "connect", "free_text", "invite")
INPUT_REQUEST_STATUSES = ("pending", "answered", "dismissed")
INPUT_REQUEST_CHANNELS = ("in_app_agent", "api_key", "mcp", "session")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ",".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class AgentInputRequest(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One question an agent asked a person, and the person's answer."""

    __tablename__ = "agent_input_requests"
    __table_args__ = (
        CheckConstraint(_in_list("kind", INPUT_REQUEST_KINDS), name="ck_agent_input_request_kind"),
        CheckConstraint(
            _in_list("status", INPUT_REQUEST_STATUSES), name="ck_agent_input_request_status"
        ),
        CheckConstraint(
            _in_list("requested_via", INPUT_REQUEST_CHANNELS),
            name="ck_agent_input_request_channel",
        ),
        CheckConstraint(
            "(kind = 'connect') = (connector_type IS NOT NULL)",
            name="ck_agent_input_request_connector_type",
        ),
        CheckConstraint("project_branch_id IS NULL", name="ck_agent_input_requests_unbranched"),
        Index("ix_agent_input_requests_project_status", "project_id", "status", "created_at"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    # Always NULL; see the module docstring.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    # The engagement may live on a branch that is later purged; the card
    # outlives it.
    engagement_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("agent_engagements.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    kind: str = Field(max_length=16)
    title: str = Field(max_length=200)
    body: str = Field(default="", sa_column=Column(Text, nullable=False, server_default=""))
    options: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    default_value: Optional[Any] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    connector_type: Optional[str] = Field(default=None, max_length=64)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    status: str = Field(default="pending", max_length=16)
    answer: Optional[Any] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    requested_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    # The key that asked, when a key asked. A service-account key has no
    # user to name in ``requested_by_user_id``; this keeps the audit honest.
    requested_by_api_key_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    requested_via: str = Field(max_length=16)
    conversation_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    # The ``agent.input_requested`` event, so answering can mark exactly the
    # notifications that announced this card as read.
    requested_event_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    answered_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    answered_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


__all__ = [
    "INPUT_REQUEST_CHANNELS",
    "INPUT_REQUEST_KINDS",
    "INPUT_REQUEST_STATUSES",
    "AgentInputRequest",
]
