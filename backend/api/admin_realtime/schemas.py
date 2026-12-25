"""Admin realtime response and request schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CollabStateIssue(BaseModel):
    collab_document_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str | None = None
    asset_kind: str
    asset_id: uuid.UUID
    asset_display_name: str | None = None
    doc_key: str
    hocuspocus_name: str
    materialized_text_length: int
    ydoc_state_bytes: int
    last_persisted_at: datetime | None
    updated_at: datetime


class CollabStateAuditResponse(BaseModel):
    issue_type: str
    total: int
    issues: list[CollabStateIssue]


class CollabStateRepairRequest(BaseModel):
    collab_document_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    dry_run: bool = True


class CollabStateRepairResponse(BaseModel):
    dry_run: bool
    repaired: list[uuid.UUID]
    skipped: list[uuid.UUID]


class RealtimeHealthCheck(BaseModel):
    name: str
    ok: bool
    detail: str | None = None
    action: str | None = None


class RealtimeHealthResponse(BaseModel):
    ok: bool
    checked_at: datetime
    checks: list[RealtimeHealthCheck]


class RealtimeConnectionMetric(BaseModel):
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    project_name: str | None = None
    active_connections: int


class RealtimeConnectionMetricsResponse(BaseModel):
    checked_at: datetime
    stale_after_seconds: int
    active_connections: int
    by_project: list[RealtimeConnectionMetric]


class RealtimeStaleCleanupResponse(BaseModel):
    cutoff: datetime
    cleaned: int
