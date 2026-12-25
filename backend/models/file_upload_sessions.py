"""Resumable chunked-upload sessions for large project files.

A single-request upload is bounded by whatever body size the reverse
proxy in front of the API accepts (``client_max_body_size``, 50 MB in
the bundled nginx config) and by the API process holding the whole body
in memory. Neither bound is negotiable for a multi-gigabyte video, so
large files arrive as a sequence of sub-bound chunks instead.

This row is the durable coordination point between those requests. The
API runs as several replicas behind a load balancer, so chunk N+1 is
routinely served by a different process than chunk N: the progress
cursor cannot live in process memory. It records what the client
declared up front, how far the transfer has actually got, and -- once
completion succeeds -- which :class:`~backend.models.file_asset.FileAsset`
the staged bytes became, which is what makes ``complete`` idempotent
under a retried request.

The session is staging, not project content. It carries
``project_branch_id`` because every project-owned row must have a branch
namespace to be writable from inside a checked-out branch, and it is
registered in ``EXACT_BRANCH_SCOPE_TABLES`` so a branch sees only its
own in-flight uploads rather than inheriting Main's.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import (
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)

UPLOAD_SESSION_OPEN = "open"
UPLOAD_SESSION_COMPLETED = "completed"
UPLOAD_SESSION_ABORTED = "aborted"
UPLOAD_FINALIZATION_STATUSES = RunStatusVocabulary(
    queued=("finalizing",),
    running="checking",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "aborted"),
)


class FileUploadSession(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, RunLeaseMixin, SQLModel, table=True
):
    """One in-flight chunked upload and the file it finally produced."""

    __tablename__ = "file_upload_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'finalizing', 'checking', 'stalled', 'failed', "
            "'completed', 'aborted')",
            name="ck_file_upload_sessions_status",
        ),
        run_lease_activity_index("file_upload_sessions", UPLOAD_FINALIZATION_STATUSES),
        run_dispatch_activity_index("file_upload_sessions", UPLOAD_FINALIZATION_STATUSES),
        CheckConstraint(
            "size_bytes > 0 AND chunk_bytes > 0 AND received_bytes >= 0 "
            "AND received_bytes <= size_bytes",
            name="ck_file_upload_sessions_byte_bounds",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    filename: str = Field(max_length=512)
    content_type: str = Field(max_length=256, default="application/octet-stream")
    #: Total size the client declared at session creation. Completion
    #: refuses to build a file until exactly this many bytes landed, so a
    #: truncated transfer can never be mistaken for a finished one.
    size_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    #: Server-chosen chunk size. The client does not get to pick it: the
    #: part index is derived from it on both sides, and a client that
    #: changed it mid-transfer would silently reorder the file.
    chunk_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    received_bytes: int = Field(default=0, sa_column=Column(BigInteger, nullable=False, default=0))
    #: Count of contiguous parts stored, which is also the index of the
    #: next part expected. Chunks are strictly sequential so the staged
    #: parts can never have a hole in them.
    received_chunks: int = Field(default=0)
    status: str = Field(default=UPLOAD_SESSION_OPEN, max_length=16, index=True)
    file_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("files.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    phase: str = Field(default="Receiving file", max_length=128)
    finalization_context: dict | None = Field(default=None, sa_column=Column(JSONB))
    error_message: str | None = Field(default=None, sa_column=Column(Text))
    completed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    cancel_requested_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    #: Declared ``timezone=True`` explicitly rather than through the
    #: bare annotation: expiry is compared against an aware "now" on
    #: every chunk, and a naive column would make that comparison a
    #: TypeError in any schema built from this metadata rather than
    #: from the migration.
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True)
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )


__all__ = [
    "UPLOAD_SESSION_ABORTED",
    "UPLOAD_SESSION_COMPLETED",
    "UPLOAD_SESSION_OPEN",
    "FileUploadSession",
]
