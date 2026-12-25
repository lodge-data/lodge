"""Durable agent engagement plans.

An engagement is the agent's working memory for a full data-to-deliverable
journey (import raw data -> ontology/operations -> finished deliverable).
The playbook stages and their statuses live here, not in chat history, so
any conversation - or a future scheduled task - can pick the plan up and
resume where the last session stopped. Gates record the points where the
agent parked for operator consent (agent-task approval, automation
activation, schema confirmation); they are the engagement's punch list.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import CheckConstraint, Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

ENGAGEMENT_STATUSES = ("active", "completed", "abandoned")
# Which AI the person chose to drive the engagement: Lodge's built-in agent,
# a coding agent on their machine, or a chat assistant connected over MCP.
AGENT_CHOICES = ("built_in", "coding_agent", "chat_assistant")


class AgentEngagement(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One end-to-end engagement plan for a project."""

    __tablename__ = "agent_engagements"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','completed','abandoned')",
            name="ck_agent_engagement_status",
        ),
        CheckConstraint(
            "agent_choice IS NULL OR agent_choice IN ('built_in','coding_agent','chat_assistant')",
            name="ck_agent_engagement_agent_choice",
        ),
        Index("ix_agent_engagements_project", "tenant_id", "project_id"),
        # One ACTIVE engagement per project: the plan is the project's single
        # source of journey truth; parallel active plans would fork it.
        Index(
            "uq_agent_engagements_one_active",
            "project_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where="status = 'active'",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    name: str = Field(max_length=256)
    goal: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(default="active", max_length=32)
    # Ordered stage list: [{key, title, status, notes, updated_at}].
    # Stage keys/titles seed from the playbook at create time so the stored
    # plan is self-describing even if the playbook evolves later.
    stages: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    # Operator punch list: [{key, title, gate_kind, detail, status,
    # created_at, cleared_at}]. gate_kind names the consent surface
    # (schema_confirm, package_approval, branch_merge, operator_input).
    gates: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    playbook_version: str = Field(default="", max_length=32)
    agent_choice: Optional[str] = Field(default=None, max_length=32)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    updated_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = ["AGENT_CHOICES", "ENGAGEMENT_STATUSES", "AgentEngagement"]
