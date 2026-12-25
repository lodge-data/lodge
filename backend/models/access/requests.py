"""Access request — "can I have role X on project Y?" workflow.

A requester creates a pending row. A project admin decides it.
Approval auto-grants the requested role via ``add_member`` and
flips the status to ``approved``; denial just flips to ``denied``
(no grant, optional reason). Every state change emits a
``DomainEvent`` so the activity feed + notification dispatcher can
react.

One pending request per (project_id, requested_by) — re-submitting
returns the existing pending row so a noisy UI can't clog the admin
queue. After a decision lands, the requester can create a new
request if the situation changes (re-request after denial is allowed
once the prior request is no longer pending).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Text
from sqlmodel import Field, Index, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AccessRequest(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "access_requests"
    __table_args__ = (
        Index("ix_access_request_project", "project_id"),
        Index("ix_access_request_requester", "requested_by"),
        Index("ix_access_request_status", "status"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied')",
            name="ck_access_request_status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    requested_by: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    role_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("role_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    status: str = Field(default="pending", max_length=16)
    reason: Optional[str] = Field(default=None, sa_column=Column(Text))
    decided_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    decided_at: Optional[datetime] = Field(default=None, index=True)
    decision_note: Optional[str] = Field(default=None, sa_column=Column(Text))
