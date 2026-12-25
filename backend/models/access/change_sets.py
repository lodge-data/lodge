"""Access change sets: a drafted change to who sees what, waiting for a person.

An agent (API key, MCP or the in-app agent) may read a project's access setup
and draft any change to it, but it may never write access configuration. The
draft is stored here with its validated operations. A person with access
administration authority approves it, and the change is then applied in one
transaction as that person, through the same services the admin screens use.
``inverse_operations`` records how to put everything back, so the whole change
reverts as one unit.

A change set is project authorization control plane, written and read on
Main only (see ``MAIN_ONLY_PROJECT_TABLES``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

CHANGE_SET_STATUSES = ("pending", "applied", "rejected", "reverted")
CHANGE_SET_CHANNELS = ("in_app_agent", "api_key", "mcp", "session")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(value) for value in values)})"


class AccessChangeSet(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One drafted access change and what became of it."""

    __tablename__ = "access_change_sets"
    __table_args__ = (
        CheckConstraint(
            _in_list("status", CHANGE_SET_STATUSES), name="ck_access_change_set_status"
        ),
        CheckConstraint(
            _in_list("requested_via", CHANGE_SET_CHANNELS), name="ck_access_change_set_channel"
        ),
        Index("ix_access_change_sets_project_status", "project_id", "status", "created_at"),
        # Retrying a draft with the same key returns the first draft instead of
        # queuing a second approval for the same change.
        Index(
            "ux_access_change_sets_idempotency",
            "project_id",
            "idempotency_key",
            unique=True,
            postgresql_where="idempotency_key IS NOT NULL",
        ),
        # The governance worker looks for changes with deletes still waiting
        # after every drain, so the lookup reads only those rows.
        Index(
            "ix_access_change_sets_pending_cleanup",
            "id",
            postgresql_where="pending_cleanup IS NOT NULL",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    title: str = Field(max_length=200)
    summary: str = Field(default="", sa_column=Column(Text, nullable=False, server_default=""))
    operations: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    status: str = Field(default="pending", max_length=16)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    # sha256 of the canonical draft, so a reused key with a different draft
    # is refused instead of silently returning the first one.
    request_digest: str = Field(max_length=64)
    requested_by_user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    requested_by_api_key_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    requested_via: str = Field(max_length=16)
    # The decision card that asks a person to approve this change.
    input_request_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("agent_input_requests.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    # The governance job computing who would see what if this were applied.
    preview_job_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    decided_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    decided_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    decision_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    # What applying created, keyed by operation position, and the operations
    # that undo the whole change.
    applied_result: Optional[dict[str, Any]] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    inverse_operations: Optional[list[dict[str, Any]]] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    # Key and dimension deletes waiting for this change's rule removals to
    # finish, done by the governance worker. None when nothing is waiting.
    pending_cleanup: Optional[list[dict[str, Any]]] = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    reverted_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    reverted_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


__all__ = ["CHANGE_SET_CHANNELS", "CHANGE_SET_STATUSES", "AccessChangeSet"]
