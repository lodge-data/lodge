"""Shared object-name metadata helpers for cloud file providers."""

from __future__ import annotations

from typing import Optional

_MIME_BY_EXT: dict[str, str] = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".xml": "application/xml",
    ".html": "text/html",
    ".htm": "text/html",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".zip": "application/zip",
    ".gz": "application/gzip",
}


def has_allowed_extension(key: str, extensions: list[str]) -> bool:
    lowered = key.lower()
    return any(
        lowered.endswith(ext.lower() if ext.startswith(".") else f".{ext.lower()}")
        for ext in extensions
    )


def guess_mime(key: str) -> str:
    lowered = key.lower()
    last_dot = lowered.rfind(".")
    if last_dot < 0:
        return "application/octet-stream"
    return _MIME_BY_EXT.get(lowered[last_dot:], "application/octet-stream")


def folder_path(key: str) -> Optional[str]:
    if "/" not in key:
        return None
    return key.rsplit("/", 1)[0]


__all__ = ["folder_path", "guess_mime", "has_allowed_extension"]
