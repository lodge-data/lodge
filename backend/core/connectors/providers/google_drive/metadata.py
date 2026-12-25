"""Google Drive metadata conversion helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from backend.core.storage.base import FileInfo

GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
GOOGLE_SHEET_MIME = "application/vnd.google-apps.spreadsheet"
GOOGLE_SLIDES_MIME = "application/vnd.google-apps.presentation"
GOOGLE_FOLDER_MIME = "application/vnd.google-apps.folder"

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

GOOGLE_NATIVE_EXPORTS = {
    GOOGLE_DOC_MIME: (DOCX_MIME, ".docx"),
    GOOGLE_SHEET_MIME: (XLSX_MIME, ".xlsx"),
    GOOGLE_SLIDES_MIME: (PPTX_MIME, ".pptx"),
}

# Google native types we genuinely cannot ingest. Folders are traversed during
# scoped sync; shortcuts and UI-only types stay skipped.
GOOGLE_APPS_SKIP = {
    "application/vnd.google-apps.form",
    "application/vnd.google-apps.map",
    "application/vnd.google-apps.site",
    "application/vnd.google-apps.drawing",
    "application/vnd.google-apps.shortcut",
}


def folder_query(folder_id: str) -> str:
    escaped = folder_id.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}' in parents"


def should_include_drive_file(file_metadata: dict) -> bool:
    """Filter out only Google Drive items Lodge can never ingest."""
    mime = file_metadata.get("mimeType", "")
    name = file_metadata.get("name", "")
    if mime in GOOGLE_APPS_SKIP:
        return False
    # Office lock/temp files are never useful.
    if name.lower().startswith("~$"):
        return False
    return True


def drive_file_to_info(
    file_metadata: dict,
    *,
    ancestry_resolver: Callable[[str | None], list[dict[str, str]]],
    provider_ancestry: list[dict[str, str]] | None = None,
) -> FileInfo:
    modified = file_metadata.get("modifiedTime", "")
    if modified:
        modified_dt = datetime.fromisoformat(modified.replace("Z", "+00:00"))
    else:
        modified_dt = datetime.now(timezone.utc)

    if provider_ancestry is None:
        parents = list(file_metadata.get("parents") or [])
        ancestry = ancestry_resolver(parents[0]) if parents else []
    else:
        ancestry = [dict(item) for item in provider_ancestry]

    folder_path = "/".join(item["name"] for item in ancestry) or None
    provider_mime = file_metadata.get("mimeType", "application/octet-stream")
    provider_name = file_metadata.get("name", file_metadata["id"])
    exported = GOOGLE_NATIVE_EXPORTS.get(provider_mime)
    name = provider_name
    mime_type = provider_mime
    provider_original_name = None
    provider_mime_type = None
    if exported is not None:
        mime_type, suffix = exported
        provider_original_name = provider_name
        provider_mime_type = provider_mime
        if not name.lower().endswith(suffix):
            name = f"{name}{suffix}"

    return FileInfo(
        path=file_metadata["id"],
        name=name,
        size=int(file_metadata.get("size", 0)),
        modified_at=modified_dt,
        mime_type=mime_type,
        content_hash=file_metadata.get("md5Checksum"),
        folder_path=folder_path,
        provider_ancestry=ancestry,
        provider_mime_type=provider_mime_type,
        provider_original_name=provider_original_name,
    )
