"""Sitewide broadcast messages shown as banners at the top of every page.

Operators use these to announce planned maintenance, feature releases,
or critical notices. Messages have a severity, a scheduled window, a
target audience, and a dismissible flag.

Plain text only. No HTML or markdown — rendering user-provided HTML in
the banner would be an XSS foot-gun, and markdown adds complexity with
little operator benefit.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class BroadcastMessage(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "broadcast_messages"

    message: str = Field(max_length=2000)

    # "info" (blue) | "warning" (amber) | "critical" (red)
    severity: str = Field(default="info", max_length=16, index=True)

    # Scheduling window. Both optional so operators can create an
    # indefinite banner that's active immediately.
    starts_at: Optional[datetime] = Field(default=None, index=True)
    ends_at: Optional[datetime] = Field(default=None, index=True)

    dismissible: bool = Field(default=True)

    # "all" | "authenticated" | "admins"
    target_audience: str = Field(default="all", max_length=32, index=True)

    # Null means global. Non-null scopes the banner to a single project;
    # active endpoints still enforce project access before returning it.
    project_id: Optional[uuid.UUID] = Field(default=None, foreign_key="projects.id", index=True)

    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class BroadcastMessageCreate(SQLModel):
    message: str
    severity: str = "info"
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    dismissible: bool = True
    target_audience: str = "all"
    project_id: Optional[uuid.UUID] = None


class BroadcastMessageUpdate(SQLModel):
    message: Optional[str] = None
    severity: Optional[str] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    dismissible: Optional[bool] = None
    target_audience: Optional[str] = None
    project_id: Optional[uuid.UUID] = None


class BroadcastMessageRead(SQLModel):
    id: uuid.UUID
    created_at: datetime
    message: str
    severity: str
    starts_at: Optional[datetime]
    ends_at: Optional[datetime]
    dismissible: bool
    target_audience: str
    project_id: Optional[uuid.UUID]
    project_name: Optional[str] = None
    created_by: Optional[uuid.UUID]


class ActiveBroadcastMessage(SQLModel):
    """The shape returned to non-admin clients by GET /broadcast/active.

    Omits metadata (created_by, target_audience) that regular users
    shouldn't care about. Only the fields the banner needs to render.
    """

    id: uuid.UUID
    message: str
    severity: str
    dismissible: bool


VALID_SEVERITIES = frozenset({"info", "warning", "critical"})
VALID_AUDIENCES = frozenset({"all", "authenticated", "admins"})
