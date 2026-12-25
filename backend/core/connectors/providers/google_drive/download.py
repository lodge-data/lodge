"""Google Drive file download and native export helpers."""

from __future__ import annotations

import hashlib
import hmac
import io
import logging
from typing import BinaryIO, Callable

from backend.core.connectors.providers.google_drive.metadata import (
    DOCX_MIME,
    GOOGLE_DOC_MIME,
    GOOGLE_FOLDER_MIME,
    GOOGLE_SHEET_MIME,
    GOOGLE_SLIDES_MIME,
    PPTX_MIME,
    XLSX_MIME,
    folder_query,
)

logger = logging.getLogger(__name__)


class DriveSelectionError(ValueError):
    """A safe, actionable reason a selected Drive file cannot be imported."""


def download_drive_file_to(
    service,
    file_id: str,
    destination: BinaryIO,
    *,
    expected_size: int,
    expected_md5: str,
    downloader_cls,
    checkpoint: Callable[[int], None],
) -> str:
    """Download a selected binary file in bounded chunks and verify its source hash."""
    if expected_size <= 0 or len(expected_md5) != 32:
        raise ValueError("A positive source size and Drive MD5 are required")

    class VerifiedWriter:
        def __init__(self) -> None:
            self.size = 0
            self.md5 = hashlib.md5(usedforsecurity=False)
            self.sha256 = hashlib.sha256()

        def write(self, chunk: bytes) -> int:
            checkpoint(self.size)
            if self.size + len(chunk) > expected_size:
                raise ValueError("Drive returned more bytes than the selected file size")
            written = destination.write(chunk)
            if written != len(chunk):
                raise OSError("Could not stage the complete Drive file")
            self.md5.update(chunk)
            self.sha256.update(chunk)
            self.size += written
            checkpoint(self.size)
            return written

    writer = VerifiedWriter()
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    downloader = downloader_cls(writer, request, chunksize=8 * 1024 * 1024)
    done = False
    while not done:
        checkpoint(writer.size)
        _, done = downloader.next_chunk(num_retries=3)
    if writer.size != expected_size or not hmac.compare_digest(
        writer.md5.hexdigest(), expected_md5.lower()
    ):
        raise ValueError("Drive file changed or its download was incomplete")
    destination.seek(0)
    return writer.sha256.hexdigest()


def verify_drive_file_selection(
    service, file_id: str, *, expected_size: int, expected_md5: str, config: dict,
    checkpoint: Callable[[], None] | None = None,
) -> None:
    """Refuse changed files and files moved out of the selected source scope."""
    metadata = (
        service.files()
        .get(
            fileId=file_id,
            fields="id,size,md5Checksum,parents,driveId,trashed",
            supportsAllDrives=True,
        )
        .execute()
    )
    if (
        metadata.get("id") != file_id
        or metadata.get("trashed")
        or int(metadata.get("size") or 0) != expected_size
        or not hmac.compare_digest(
            str(metadata.get("md5Checksum") or "").lower(), expected_md5.lower()
        )
    ):
        raise DriveSelectionError("The selected Drive file changed during transfer")
    selected_files = set(config.get("file_ids") or [])
    selected_folders = set(config.get("folder_ids") or [])
    if not selected_files and not selected_folders and config.get("folder_id"):
        selected_folders.add(config["folder_id"])
    if file_id in selected_files:
        return
    if selected_files or selected_folders:
        # Drive can omit parents for individually shared files even when they
        # are visible in a shared folder. Verify against a fresh folder listing
        # rather than assuming a missing parent means the file was moved.
        if not metadata.get("parents") and _listed_in_selected_folders(
            service, file_id, selected_folders, config.get("drive_id"), checkpoint
        ):
            return
        pending = list(metadata.get("parents") or [])
        seen: set[str] = set()
        while pending:
            folder_id = pending.pop()
            if folder_id in selected_folders:
                return
            if folder_id in seen:
                continue
            seen.add(folder_id)
            parent = (
                service.files()
                .get(fileId=folder_id, fields="id,parents,trashed", supportsAllDrives=True)
                .execute()
            )
            if parent.get("id") != folder_id or parent.get("trashed"):
                raise DriveSelectionError("The selected Drive folder is unavailable")
            pending.extend(parent.get("parents") or [])
        raise DriveSelectionError("The Drive file is no longer in the selected folders")
    if config.get("drive_id") and metadata.get("driveId") != config["drive_id"]:
        raise DriveSelectionError("The Drive file is no longer in the selected shared drive")


def _listed_in_selected_folders(service, file_id, folders, drive_id, checkpoint) -> bool:
    pending = list(folders)
    seen: set[str] = set()
    while pending:
        folder = pending.pop()
        if folder in seen:
            continue
        seen.add(folder)
        token = None
        while True:
            if checkpoint is not None:
                checkpoint()
            kwargs = {
                "q": f"trashed = false and {folder_query(folder)}",
                "fields": "nextPageToken,files(id,mimeType)",
                "pageSize": 1000,
                "supportsAllDrives": True,
                "includeItemsFromAllDrives": True,
                "corpora": "drive" if drive_id else "allDrives",
            }
            if drive_id:
                kwargs["driveId"] = drive_id
            if token:
                kwargs["pageToken"] = token
            response = service.files().list(**kwargs).execute()
            for item in response.get("files", []):
                if item.get("id") == file_id:
                    return True
                if item.get("mimeType") == GOOGLE_FOLDER_MIME and item.get("id"):
                    pending.append(item["id"])
            token = response.get("nextPageToken")
            if not token:
                break
    return False


def read_drive_file_sync(service, file_id: str, *, downloader_cls) -> bytes:
    from googleapiclient.errors import HttpError

    meta = (
        service.files()
        .get(fileId=file_id, fields="mimeType,name", supportsAllDrives=True)
        .execute()
    )
    mime_type = meta.get("mimeType", "")

    try:
        # Google native types must be exported. Pick a format the downstream
        # extractor or table parser can handle.
        if mime_type == GOOGLE_DOC_MIME:
            request = service.files().export_media(fileId=file_id, mimeType=DOCX_MIME)
        elif mime_type == GOOGLE_SHEET_MIME:
            request = service.files().export_media(fileId=file_id, mimeType=XLSX_MIME)
        elif mime_type == GOOGLE_SLIDES_MIME:
            request = service.files().export_media(fileId=file_id, mimeType=PPTX_MIME)
        else:
            request = service.files().get_media(fileId=file_id, supportsAllDrives=True)

        buf = io.BytesIO()
        downloader = downloader_cls(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()

        return buf.getvalue()
    except HttpError as exc:
        name = meta.get("name", file_id)
        logger.warning("Cannot download %s (%s): %s", name, file_id, exc)
        raise FileNotFoundError(f"Cannot download {name}: {exc}") from exc
