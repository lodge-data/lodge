"""Self-serve organization data exports.

An organization administrator asks for every row and every original file the
organization holds. Building that archive is bounded by the size of the
organization, not by a request, so a worker builds it and this row is what
makes the job observable, cancellable, recoverable, downloadable and, once its
retention window passes, removable.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import model_validator
from sqlalchemy import BigInteger, Column, ForeignKey, Index, Integer, String, Text, text
from sqlmodel import Field, SQLModel

from backend.core.runtime.contract import (
    RunLeaseMixin,
    RunStatusVocabulary,
    active_status_predicate,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.core.runtime.health import RunHealth, run_health
from backend.models.base import TimestampMixin, UUIDMixin

TENANT_DATA_EXPORT_TABLE = "tenant_data_exports"

#: ``stalled`` is not terminal: an export that stops reporting is shown as
#: stalled and returns to ``running`` on its next progress write.
TENANT_DATA_EXPORT_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "cancelled"),
)

#: Whether the requesting administrator has been told the archive is ready.
NOTIFICATION_PENDING = "pending"
NOTIFICATION_SENT = "sent"
#: The deployment has no email sender or public address, so no email can go.
NOTIFICATION_UNAVAILABLE = "unavailable"


class TenantDataExport(UUIDMixin, TimestampMixin, RunLeaseMixin, SQLModel, table=True):
    """One requested archive of an organization's data."""

    __tablename__ = TENANT_DATA_EXPORT_TABLE
    __table_args__ = (
        Index("ix_tenant_data_exports_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_tenant_data_exports_cancel_requested_by",
            "cancel_requested_by",
            postgresql_where=text("cancel_requested_by IS NOT NULL"),
        ),
        # One live export per organization. Enqueue also serializes on an
        # advisory lock so a second request returns the running export
        # instead of failing on this index.
        Index(
            "uq_tenant_data_exports_one_active",
            "tenant_id",
            unique=True,
            postgresql_where=text(active_status_predicate("status", TENANT_DATA_EXPORT_STATUSES)),
        ),
        Index(
            "ix_tenant_data_exports_expiry",
            "expires_at",
            postgresql_where=text("archive_key IS NOT NULL"),
        ),
        run_lease_activity_index(TENANT_DATA_EXPORT_TABLE, TENANT_DATA_EXPORT_STATUSES),
        run_dispatch_activity_index(TENANT_DATA_EXPORT_TABLE, TENANT_DATA_EXPORT_STATUSES),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    )
    requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), index=True),
    )
    status: str = Field(default="queued", max_length=32)
    #: What the worker is doing now, in words an administrator can read.
    stage: str = Field(default="queued", max_length=128)
    #: Why the export failed, in words an administrator can act on.
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    #: Object key of the finished archive. Cleared when it expires.
    archive_key: Optional[str] = Field(default=None, max_length=512)
    archive_bytes: Optional[int] = Field(default=None, sa_type=BigInteger)
    table_count: int = Field(
        default=0, sa_type=Integer, sa_column_kwargs={"nullable": False, "server_default": "0"}
    )
    row_count: int = Field(
        default=0, sa_type=BigInteger, sa_column_kwargs={"nullable": False, "server_default": "0"}
    )
    file_count: int = Field(
        default=0, sa_type=Integer, sa_column_kwargs={"nullable": False, "server_default": "0"}
    )
    #: Sources the archive could not read (a stored file that no longer
    #: exists, a data table whose stored rows are gone). Each one is listed
    #: with its reason in the archive's manifest.json.
    unreadable_count: int = Field(
        default=0, sa_type=Integer, sa_column_kwargs={"nullable": False, "server_default": "0"}
    )
    notification: str = Field(
        default=NOTIFICATION_PENDING,
        sa_column=Column(String(16), nullable=False, server_default=NOTIFICATION_PENDING),
    )
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)
    #: When the finished archive stops being downloadable and is deleted.
    expires_at: Optional[datetime] = Field(default=None)
    #: When the expiry sweep deleted the archive.
    expired_at: Optional[datetime] = Field(default=None)
    cancel_requested_at: Optional[datetime] = Field(default=None)
    cancel_requested_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )


class TenantDataExportRead(SQLModel):
    id: uuid.UUID
    status: str
    stage: str
    error: Optional[str]
    archive_bytes: Optional[int]
    table_count: int
    row_count: int
    file_count: int
    unreadable_count: int
    notification: str
    work_units_done: int = 0
    work_units_total: Optional[int] = None
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    expires_at: Optional[datetime]
    expired_at: Optional[datetime]
    cancel_requested_at: Optional[datetime]
    progress_at: Optional[datetime] = None
    first_claimed_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    created_at: datetime
    #: Whether a download link can be issued now.
    downloadable: bool = False
    health: Optional[RunHealth] = None

    @model_validator(mode="after")
    def _attach_health(self) -> "TenantDataExportRead":
        # Imported here: the run kind's dispatch reaches the worker module,
        # which imports this model.
        from backend.modules.tenants.data_export_run_kind import TENANT_DATA_EXPORT_RUN_KIND

        object.__setattr__(self, "health", run_health(TENANT_DATA_EXPORT_RUN_KIND, self))
        return self


__all__ = [
    "NOTIFICATION_PENDING",
    "NOTIFICATION_SENT",
    "NOTIFICATION_UNAVAILABLE",
    "TENANT_DATA_EXPORT_STATUSES",
    "TENANT_DATA_EXPORT_TABLE",
    "TenantDataExport",
    "TenantDataExportRead",
]
