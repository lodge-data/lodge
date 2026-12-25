from __future__ import annotations

from datetime import datetime, timezone

from backend.core.storage.base import FileInfo


def make_file(
    *,
    path: str = "drive-id-abc",
    name: str = "report.pdf",
    size: int = 1024,
    mime_type: str = "application/pdf",
    modified_at: datetime | None = None,
) -> FileInfo:
    return FileInfo(
        path=path,
        name=name,
        size=size,
        modified_at=modified_at or datetime(2026, 4, 1, tzinfo=timezone.utc),
        mime_type=mime_type,
    )
