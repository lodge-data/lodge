"""Ingestion job model for tracking async batch processing."""

import uuid
from datetime import datetime
from typing import Optional

from pydantic import model_validator
from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.jobs.failure_codes import ERROR_CODE_KEY, known_failure_code
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

#: ``job_type`` of the job a connection sync writes. Readers filter on this
#: same constant so a run list cannot drift from what the dispatcher records.
CONNECTOR_SYNC_JOB_TYPE = "connector_sync"


class IngestionJob(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "ingestion_jobs"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    started_by: uuid.UUID = Field(foreign_key="users.id")
    status: str = Field(default="pending", max_length=32, index=True)
    # pending -> running -> complete | failed | cancelled

    job_type: str = Field(default="upload", max_length=64)
    # "upload" (single doc), "sync" (connector sync), "bulk_upload"
    # (multiple docs), "dedup" (entity dedup sweep), "datatable_upload"
    # (CSV/Excel into a DataTable via the async COPY path).

    # Populated by `dispatch_connector_sync` for connector-driven syncs;
    # NULL for upload / bulk_upload jobs that aren't connector-attached.
    # Indexed so the admin sync-history endpoint can fetch the last N
    # runs for a connector without scanning the whole job table.
    connector_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("connector_configs.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )

    # The managed-pipeline run and step that started a connector sync. Every
    # sync since connections stopped syncing on their own records both; older
    # rows leave them NULL.
    pipeline_run_id: Optional[uuid.UUID] = Field(default=None)
    pipeline_node_key: Optional[str] = Field(default=None, max_length=128)

    total_files: int = Field(default=0)
    processed_files: int = Field(default=0)
    skipped_files: int = Field(default=0)
    failed_files: int = Field(default=0)

    error_message: Optional[str] = Field(default=None, sa_column=Column(Text))
    # Also holds ``error_code`` when a failure is one the user fixes in
    # settings (see backend.core.jobs.failure_codes).
    result_details: Optional[dict] = Field(default=None, sa_column=Column(JSONB))

    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)


class IngestionJobRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    started_by: uuid.UUID
    status: str
    job_type: str
    connector_id: Optional[uuid.UUID] = None
    total_files: int
    processed_files: int
    skipped_files: int
    failed_files: int
    error_message: Optional[str] = None
    result_details: Optional[dict] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    # The fixable cause of a failed job (``ai_not_configured``), read from
    # ``result_details``.
    error_code: Optional[str] = None

    @model_validator(mode="after")
    def _read_failure_code(self) -> "IngestionJobRead":
        if self.error_code is None and self.status == "failed" and self.result_details:
            self.error_code = known_failure_code(self.result_details.get(ERROR_CODE_KEY))
        return self
