"""Admin compliance API response schemas."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from pydantic import BaseModel


class UserExportResponse(BaseModel):
    """Response envelope for GDPR portability export."""

    user_id: uuid.UUID
    exported_at: str
    manifest_version: int
    sections: dict[str, dict[str, Any]]
    truncated_any: bool


class EraseSectionReport(BaseModel):
    label: str
    strategy: str
    rows_affected: int


class EraseResponse(BaseModel):
    """GDPR Article 17 erasure report."""

    user_id: uuid.UUID
    heir_user_id: Optional[uuid.UUID] = None
    dry_run: bool
    sections: list[EraseSectionReport]
    retained_sections: list[str]
    user_row_deleted: bool
    total_rows_affected: int


class TenantExportResponse(BaseModel):
    """Response envelope for a tenant-level data portability export."""

    tenant_id: Optional[uuid.UUID]
    exported_at: str
    manifest_version: int
    sections: dict[str, dict[str, Any]]
    truncated_any: bool
