"""Result types returned by ingestion pipeline operations."""

import uuid
from dataclasses import dataclass, field
from typing import Optional


class IngestionCancelled(Exception):
    """The caller stopped ingestion before its final storage transaction."""


@dataclass
class ProcessResult:
    filename: str
    status: str  # "processed", "skipped", "failed"
    asset_kind: str = "document"
    document_id: uuid.UUID | None = None
    file_id: uuid.UUID | None = None
    chunk_count: int = 0
    error: str | None = None


@dataclass
class SyncResult:
    files_found: int = 0
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    results: list[ProcessResult] = field(default_factory=list)
    # Code of the first per-file failure the user fixes in settings
    # (see backend.core.jobs.failure_codes), else None.
    failure_code: Optional[str] = None
