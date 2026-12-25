"""Project mail queue, sender pool, and delivery policy."""

import uuid
from datetime import datetime, time

from sqlalchemy import Column, Computed, DateTime, Text
from sqlmodel import Field, SQLModel


class OutboxSchedule(SQLModel, table=True):
    __tablename__ = "outbox_schedules"

    project_id: uuid.UUID = Field(primary_key=True, foreign_key="projects.id")
    tenant_id: uuid.UUID | None = Field(default=None, foreign_key="tenants.id")
    enabled: bool = False
    connector_id: uuid.UUID | None = Field(default=None, foreign_key="connector_configs.id")
    enabled_by: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    timezone_name: str
    starts_at: time
    ends_at: time
    daily_limit: int
    weekdays: int


class OutboxSender(SQLModel, table=True):
    """One sending mailbox in a project's Outbox pool with its own daily cap and ramp."""

    __tablename__ = "outbox_senders"

    project_id: uuid.UUID = Field(primary_key=True, foreign_key="projects.id")
    connector_id: uuid.UUID = Field(primary_key=True, foreign_key="connector_configs.id")
    tenant_id: uuid.UUID | None = Field(default=None, foreign_key="tenants.id", index=True)
    enabled: bool = True
    daily_limit: int = 20
    #: When set, the sender ramps from 5/day (+5 every 4 local days) up to ``daily_limit``.
    warmup_started_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    added_by: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class OutboxMessage(SQLModel, table=True):
    __tablename__ = "outbox_messages"

    id: uuid.UUID = Field(primary_key=True)
    project_id: uuid.UUID = Field(primary_key=True, foreign_key="projects.id")
    tenant_id: uuid.UUID | None = Field(default=None, foreign_key="tenants.id")
    queued_by: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    #: Pinned or assigned sending mailbox; ``None`` until claimed for unpinned cold sends.
    connector_id: uuid.UUID | None = Field(default=None, foreign_key="connector_configs.id")
    recipient: str
    subject: str
    body: str = Field(sa_column=Column(Text, nullable=False))
    status: str = "queued"
    queued_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    #: The earliest time the worker may send it; ``None`` sends at the next open slot.
    send_after: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    due_at: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime(timezone=True), Computed("COALESCE(send_after, queued_at)", persisted=True)
        ),
    )
    attempted_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    completed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    provider_message_id: str | None = None
    provider_thread_id: str | None = None
    rfc_message_id: str | None = None
    in_reply_to: str | None = None
    error: str | None = None
