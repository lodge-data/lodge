"""Agent search exploration records — one row per agent search call.

The defensibility backbone for agent retrieval: every search persists its
query, options, the ranked frontier (top-N with scores and signals), and
per-source candidate counts. Rolled up per conversation/run this answers
"how do we know the agent didn't skip the useful information?" with data:
frontier N · read M · cited K (see
backend/modules/search/agent_search/exploration.py).

Distinct from ``search_queries`` (operator cmd-K analytics): these are
conversation-scoped agent telemetry with frontier payloads.

Retained by the scheduled retention purge using ``created_at`` so agent
telemetry does not grow without a storage contract.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import Column, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class AgentSearchExploration(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One agent search: query, options, frontier, source counts."""

    __tablename__ = "agent_search_explorations"
    __table_args__ = (
        Index(
            "ix_agent_search_exploration_project_created",
            "tenant_id",
            "project_id",
            "created_at",
        ),
        Index(
            "ix_agent_search_exploration_conversation",
            "conversation_id",
            "created_at",
        ),
    )

    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    conversation_id: Optional[uuid.UUID] = Field(default=None)
    user_id: uuid.UUID = Field(foreign_key="users.id")
    # Truncated at write time so a pathological query can't blow up a row.
    query: str = Field(max_length=512)
    tool_name: str = Field(default="search_project_assets", max_length=64)
    options: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    frontier_size: int = Field(default=0)
    #: Per-source candidate counts, e.g. {"vector": 28, "name_match": 9,
    #: "lexical": 31, "graph_expansion": 4}.
    source_counts: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    #: Ranked frontier, capped at 50 entries:
    #: [{kind, id, name, score, signals, introduced_by, locator}].
    frontier: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]")
    )
