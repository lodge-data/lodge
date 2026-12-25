"""The provider facts a file sync compares to tell a rename or a move from no change."""

from __future__ import annotations

from typing import Any


def connector_file_metadata(file_info: Any) -> dict[str, Any]:
    """The metadata a connection's document keeps about the provider file it came from."""
    metadata: dict[str, Any] = {
        "source_id": file_info.path,
        "size_bytes": file_info.size,
        "modified_at": file_info.modified_at.isoformat(),
    }
    if file_info.content_hash:
        metadata["md5"] = file_info.content_hash
    if file_info.folder_path:
        metadata["folder_path"] = file_info.folder_path
    if file_info.provider_ancestry:
        metadata["provider_ancestry"] = [dict(item) for item in file_info.provider_ancestry]
    return metadata


def folder_metadata_changed(old_metadata: dict[str, Any], new_metadata: dict[str, Any]) -> bool:
    """Whether the file now sits in a different folder than the document records."""
    return old_metadata.get("folder_path") != new_metadata.get(
        "folder_path"
    ) or old_metadata.get("provider_ancestry") != new_metadata.get("provider_ancestry")
