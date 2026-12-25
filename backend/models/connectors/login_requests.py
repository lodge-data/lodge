"""Asking a teammate to put a source on their own login.

Someone who can edit a project's sources asks a named teammate to sign in.
The teammate answers by choosing one of their logins (or connecting a new
one), and the source switches to it through the same checks as Switch login.
One row is one source. Rows sent together share ``requested_event_id``: the
teammate gets one notification for all of them.

A request belongs to the two people and the project, not to a checkout: it is
in ``UNBRANCHED_PLANE_TABLES``. ``connector_id`` is the source's logical id;
the switch applies in the scope the teammate answers from, exactly as if they
had pressed Switch login themselves. ``project_branch_id`` exists only because
that plane's contract requires the column with a NULL-only check.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

LOGIN_REQUEST_STATUSES = ("pending", "fulfilled", "declined", "cancelled")


class ConnectorLoginRequest(UUIDMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "connector_login_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN (" + ",".join(f"'{status}'" for status in LOGIN_REQUEST_STATUSES) + ")",
            name="ck_connector_login_request_status",
        ),
        CheckConstraint("project_branch_id IS NULL", name="ck_connector_login_requests_unbranched"),
        Index("ix_connector_login_requests_project_status", "project_id", "status"),
        # Resolving a request checks whether its announcement still has open rows.
        Index(
            "ix_connector_login_requests_pending_event",
            "requested_event_id",
            postgresql_where="status = 'pending'",
        ),
        # At most one open request per source: asking again replaces the ask.
        Index(
            "uq_connector_login_requests_pending_connector",
            "connector_id",
            unique=True,
            postgresql_where="status = 'pending'",
        ),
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
    connector_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("connector_configs.id", ondelete="CASCADE"), nullable=False)
    )
    connector_type: str = Field(max_length=64)
    requested_by_user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    recipient_user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    status: str = Field(default="pending", max_length=16)
    # The ``connector.login.requested`` event, so resolving a request marks
    # exactly the notifications that announced it as read.
    requested_event_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    resolved_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


__all__ = ["LOGIN_REQUEST_STATUSES", "ConnectorLoginRequest"]
