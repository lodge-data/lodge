"""Breakdown and sample helpers for connector previews."""

from __future__ import annotations

from typing import Any

from backend.core.ingestion.categories import ALL_CATEGORIES, DataCategory
from backend.core.storage.base import FileInfo

# Sample size cap per-category in the stored result so a 10k-file
# connector doesn't write a multi-megabyte JSONB row.
_FILE_SAMPLE_PER_CATEGORY = 50

# Rough byte-to-token ratio for English text. PDFs and DOCX are denser
# than plain text but most use cases land in 3-5 bytes/token range.
_BYTES_PER_TOKEN = 4

# Approximate ratio of extracted output tokens to input tokens for
# entity extraction (the agent typically returns ~10% of input as JSON).
_EXTRACTION_OUTPUT_RATIO = 0.10

# Time estimates per file by category (very rough). Used so the admin
# gets an order-of-magnitude duration. Tuned for a worker with 8 slots.
_SECONDS_PER_FILE_BY_CATEGORY: dict[DataCategory, float] = {
    "documents": 1.5,
    "spreadsheets": 0.5,
    "images": 0.05,
    "audio": 0.05,
    "video": 0.05,
    "other": 0.05,
}
_PARALLELISM = 8


def _empty_category_breakdown() -> dict[str, Any]:
    return {
        "new": 0,
        "modified": 0,
        "unchanged": 0,
        "failed_previously": 0,
        "skipped_permanent": 0,
        "skipped_off": 0,
        "blocked": 0,
        "total_bytes": 0,
        "bytes_to_process": 0,
        "estimated_input_tokens": 0,
        "estimated_embedding_cost_usd": 0.0,
        "estimated_extraction_cost_usd": 0.0,
        "files": [],
    }


def _empty_folder_breakdown(path: str) -> dict[str, Any]:
    if path:
        parts = path.split("/")
        parent_path = "/".join(parts[:-1]) or None
        name = parts[-1]
        depth = len(parts)
    else:
        parent_path = None
        name = "Selected scope"
        depth = 0
    return {
        "path": path,
        "name": name,
        "parent_path": parent_path,
        "depth": depth,
        "total_files": 0,
        "files_to_process": 0,
        "files_to_skip": 0,
        "total_bytes": 0,
        "new": 0,
        "modified": 0,
        "unchanged": 0,
        "failed_previously": 0,
        "skipped_permanent": 0,
        "skipped_off": 0,
        "blocked": 0,
        "by_category": {cat: 0 for cat in ALL_CATEGORIES},
        "effective_ingest": {},
        "ingest_override": None,
    }


def _folder_paths_for_file(file_info: FileInfo) -> list[str]:
    path = (file_info.folder_path or "").strip("/")
    if not path:
        return [""]
    parts = path.split("/")
    return [""] + ["/".join(parts[: idx + 1]) for idx in range(len(parts))]


def _update_folder_breakdown(
    folders: dict[str, dict[str, Any]],
    file_info: FileInfo,
    category: DataCategory,
    state: str,
) -> None:
    process = state in {"new", "modified", "failed_previously"}
    for folder_path in _folder_paths_for_file(file_info):
        folder = folders.setdefault(folder_path, _empty_folder_breakdown(folder_path))
        folder["total_files"] += 1
        folder["total_bytes"] += file_info.size
        folder["by_category"][category] += 1
        folder[state] += 1
        if process:
            folder["files_to_process"] += 1
        else:
            folder["files_to_skip"] += 1


def _file_sample(
    file_info: FileInfo,
    state: str,
    *,
    effective_mode: str | None = None,
    override_route: dict[str, str] | None = None,
) -> dict[str, Any]:
    display_name = file_info.name or file_info.path
    sample: dict[str, Any] = {
        "name": display_name,
        "size": file_info.size,
        "state": state,
        "source_path": file_info.path,
    }
    if effective_mode:
        sample["effective_mode"] = effective_mode
    if override_route:
        sample["override_scope"] = override_route["scope"]
        sample["override_path"] = override_route["path"]
    if file_info.folder_path:
        sample["folder_path"] = file_info.folder_path
    if file_info.provider_ancestry:
        sample["provider_ancestry"] = [dict(item) for item in file_info.provider_ancestry]
    if file_info.structured_group:
        sample["structured_group"] = dict(file_info.structured_group)
    return sample
