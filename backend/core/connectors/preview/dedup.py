"""Existing asset dedup helpers for connector previews."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlmodel import Session, select

from backend.core.storage.base import FileInfo
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset

FileState = str  # "new" | "modified" | "unchanged" | "failed_previously" | "skipped_permanent"


def _metadata_str(metadata: dict[str, Any] | None, key: str) -> str | None:
    if not metadata:
        return None
    value = metadata.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _ancestry_path_from_metadata(metadata: dict[str, Any] | None) -> str:
    if not metadata:
        return ""
    ancestry = metadata.get("provider_ancestry")
    if isinstance(ancestry, list) and ancestry:
        parts: list[str] = []
        for item in ancestry:
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            item_name = item.get("name")
            if isinstance(item_id, str) and item_id:
                parts.append(item_id)
            elif isinstance(item_name, str) and item_name:
                parts.append(item_name)
        if parts:
            return "/".join(parts)
    return _metadata_str(metadata, "folder_path") or ""


def _ancestry_path_from_file(file_info: FileInfo) -> str:
    if file_info.provider_ancestry:
        parts: list[str] = []
        for item in file_info.provider_ancestry:
            item_id = item.get("id")
            item_name = item.get("name")
            if item_id:
                parts.append(item_id)
            elif item_name:
                parts.append(item_name)
        if parts:
            return "/".join(parts)
    return file_info.folder_path or ""


def _path_ancestry_key(name: str | None, ancestry_path: str) -> str:
    display_name = name or ""
    return f"{ancestry_path}/{display_name}" if ancestry_path else display_name


def _content_hash_candidates(
    *,
    content_hash: str | None,
    metadata: dict[str, Any] | None,
) -> list[str]:
    candidates = [content_hash, _metadata_str(metadata, "md5")]
    seen: set[str] = set()
    result: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)
    return result


def find_existing_doc_entry(
    file_info: FileInfo,
    existing_index: dict[str, Any],
) -> dict[str, Any] | None:
    """Return the indexed connector output entry that matches a provider file."""
    by_source_path = cast(
        dict[str, dict[str, Any]],
        existing_index.get("by_source_path", existing_index),
    )
    by_content_path = cast(
        dict[tuple[str, str], dict[str, Any]],
        existing_index.get("by_content_path", {}),
    )

    existing = by_source_path.get(file_info.path)
    if existing is None:
        existing = by_source_path.get(file_info.name or file_info.path)
    if existing is None and file_info.content_hash:
        path_key = _path_ancestry_key(file_info.name, _ancestry_path_from_file(file_info))
        existing = by_content_path.get((file_info.content_hash, path_key))
    return existing


def build_existing_doc_index(
    session: Session,
    project_id: uuid.UUID,
    connector_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Index the project's existing connector outputs for dedup.

    Provider ID remains the primary match via `source_path`. For rows
    produced by the same connector, a secondary content-hash + path
    ancestry key catches providers or migrations that changed the source
    ID while preserving the file's content and folder ancestry.
    """
    rows = session.exec(select(Document).where(Document.project_id == project_id)).all()
    by_source_path: dict[str, dict[str, Any]] = {}
    by_content_path: dict[tuple[str, str], dict[str, Any]] = {}
    for document in rows:
        # A document someone deleted or archived in Lodge no longer counts as
        # synced: the next sync brings it back while the source still has it,
        # the same as a deleted connector file asset below.
        if document.archived_at is not None or document.deleted_at is not None:
            continue
        metadata = document.extra_metadata if isinstance(document.extra_metadata, dict) else None
        entry = {
            "id": document.id,
            "status": document.processing_status,
            "updated_at": document.updated_at,
            "source_path": document.source_path,
            "title": document.title,
            "content_hash": document.content_hash,
            "extra_metadata": metadata,
            "connector_config_id": document.connector_config_id,
            "archived_at": document.archived_at,
            "deleted_at": document.deleted_at,
        }
        by_source_path[document.source_path] = entry
        metadata_source_id = _metadata_str(metadata, "source_id")
        if metadata_source_id:
            by_source_path[metadata_source_id] = entry

        if connector_id is not None and document.connector_config_id != connector_id:
            continue
        path_key = _path_ancestry_key(document.title, _ancestry_path_from_metadata(metadata))
        if not path_key:
            continue
        for content_hash in _content_hash_candidates(
            content_hash=document.content_hash,
            metadata=metadata,
        ):
            by_content_path[(content_hash, path_key)] = entry

    file_rows = session.exec(select(FileAsset).where(FileAsset.project_id == project_id)).all()
    for file_asset in file_rows:
        if file_asset.archived_at is not None or file_asset.deleted_at is not None:
            continue
        metadata = (
            file_asset.extra_metadata if isinstance(file_asset.extra_metadata, dict) else None
        )
        if connector_id is not None and _metadata_str(metadata, "connector_config_id") != str(
            connector_id
        ):
            continue
        metadata_source_id = _metadata_str(metadata, "source_path") or _metadata_str(
            metadata,
            "source_id",
        )
        if not metadata_source_id:
            continue
        entry = {
            "id": file_asset.id,
            "asset_kind": "file",
            "status": "complete",
            "updated_at": file_asset.updated_at,
            "source_path": metadata_source_id,
            "title": file_asset.name,
            "content_hash": file_asset.content_hash,
            "extra_metadata": metadata,
            "connector_config_id": connector_id,
            "archived_at": file_asset.archived_at,
            "deleted_at": file_asset.deleted_at,
        }
        by_source_path[metadata_source_id] = entry
        path_key = _path_ancestry_key(file_asset.name, _ancestry_path_from_metadata(metadata))
        if not path_key:
            continue
        for content_hash in _content_hash_candidates(
            content_hash=file_asset.content_hash,
            metadata=metadata,
        ):
            by_content_path[(content_hash, path_key)] = entry

    return {
        "by_source_path": by_source_path,
        "by_content_path": by_content_path,
    }


def _table_extraction_outdated(existing: dict[str, Any], file_info: FileInfo) -> bool:
    """Retry missing/failed extraction receipts and changes to the provider revision."""
    from backend.core.ingestion.sheet_positions import (
        TABLE_FORMAT_METADATA_KEY,
        TABLE_FORMAT_VERSION,
    )

    metadata = existing.get("extra_metadata")
    if existing.get("asset_kind") != "file" or not isinstance(metadata, dict):
        return False
    # Only files read into tables; a spreadsheet kept as a plain file has no rows.
    if metadata.get("source") != "connector_spreadsheet":
        return False
    version = metadata.get(TABLE_FORMAT_METADATA_KEY)
    if not isinstance(version, int) or version < TABLE_FORMAT_VERSION:
        return True
    if (
        not metadata.get("structured_tables_synced_at")
        or not existing.get("content_hash")
        or metadata.get("structured_tables_content_hash") != existing["content_hash"]
    ):
        return True
    try:
        extracted_modified = datetime.fromisoformat(
            metadata["structured_tables_source_modified_at"]
        )
    except (KeyError, TypeError, ValueError):
        return True
    return file_info.modified_at != extracted_modified


def compute_file_state(
    file_info: FileInfo,
    existing_index: dict[str, Any],
) -> FileState:
    """Classify a single file against the existing-document index.

    Returns one of: "new", "modified", "unchanged", "failed_previously",
    "skipped_permanent". The caller is responsible for the category-mode
    check (skipped_off).

    Lookup is by the stable provider ID first, with a fall-back on the
    display name for any legacy rows stored under the human-readable
    filename. When the provider ID changed, a same-connector content-hash
    plus path-ancestry key can still match the existing row without
    collapsing identical files from different folders. After a row is
    matched, comparison still uses `file_info.modified_at >
    existing.updated_at` because some providers expose MD5 while processed
    document rows store SHA-256, so mtime remains the common no-download
    freshness signal.

    Precedence: `skipped_permanent` > `failed_previously` > an outdated
    spreadsheet extraction > mtime check.
    A file that was both failed AND updated in source will return
    `failed_previously`, not `modified` — the sync handler treats both
    the same way (re-download and reprocess), so this only affects
    preview count granularity, not correctness.

    When either timestamp is None (legacy rows without `updated_at`, or
    providers that don't expose a modified time), the mtime check is
    skipped and the file is treated as `unchanged`. A row with status !=
    "failed" and updated_at = None will therefore never be retried; this
    is intentional because such a row usually means "complete but the
    timestamp wasn't backfilled", not "needs reprocessing".
    """
    existing = find_existing_doc_entry(file_info, existing_index)
    if existing is None:
        return "new"
    if existing["status"] == "skipped_permanent":
        return "skipped_permanent"
    if existing["status"] in {"failed", "pending", "pending_embedding"}:
        return "failed_previously"
    if _table_extraction_outdated(existing, file_info):
        return "modified"
    if (
        file_info.modified_at
        and existing["updated_at"]
        and file_info.modified_at > existing["updated_at"]
    ):
        return "modified"
    return "unchanged"
