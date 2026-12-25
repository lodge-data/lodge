"""Data category classification for connector ingestion.

Each file pulled from a connector is classified into one of a small set of
categories (documents, spreadsheets, images, audio, video, other) and routed
to a handler based on the connector's per-category mode setting.

This module is pure: classification + defaults + validation. It has no
dependencies on the database, the worker, or any storage provider.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, get_args

DataCategory = Literal[
    "documents",
    "spreadsheets",
    "images",
    "audio",
    "video",
    "other",
]

IngestMode = Literal["off", "extract", "tables", "register"]

# Modes legal for each category. `register` stores the original source bytes
# as a generic FileAsset so later transforms can parse or promote them.
# Used both at PATCH validation time and at dispatch time to look up the
# right handler in the registry.
ALLOWED_MODES: dict[DataCategory, tuple[IngestMode, ...]] = {
    "documents": ("off", "extract"),
    "spreadsheets": ("off", "tables"),
    "images": ("off", "register"),
    "audio": ("off", "register"),
    "video": ("off", "register"),
    "other": ("off", "register"),
}

# Default config applied to any connector that doesn't have an `ingest`
# section in its config_json. Every category comes in: documents become
# searchable docs, spreadsheets become tables, and everything else is kept as
# its original file. `off` is an explicit opt-out per category.
DEFAULT_INGEST_CONFIG: dict[DataCategory, IngestMode] = {
    "documents": "extract",
    "spreadsheets": "tables",
    "images": "register",
    "audio": "register",
    "video": "register",
    "other": "register",
}

ALL_CATEGORIES: tuple[DataCategory, ...] = get_args(DataCategory)

# MIME → category. The fallback is extension-based; this map covers anything
# providers reliably tag with a real MIME type. Google's vendor types live
# alongside standard ones because Drive returns them on every file.
_MIME_TO_CATEGORY: dict[str, DataCategory] = {
    # documents
    "application/pdf": "documents",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "documents",
    "application/msword": "documents",
    "application/rtf": "documents",
    "application/vnd.oasis.opendocument.text": "documents",
    "application/vnd.google-apps.document": "documents",
    "application/vnd.google-apps.presentation": "documents",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "documents",
    "application/vnd.ms-powerpoint": "documents",
    "text/plain": "documents",
    "text/markdown": "documents",
    "text/html": "documents",
    # spreadsheets
    "text/csv": "spreadsheets",
    "text/tab-separated-values": "spreadsheets",
    "application/vnd.ms-excel": "spreadsheets",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "spreadsheets",
    "application/vnd.ms-excel.sheet.macroenabled.12": "spreadsheets",
    "application/vnd.oasis.opendocument.spreadsheet": "spreadsheets",
    "application/vnd.google-apps.spreadsheet": "spreadsheets",
    # images
    "image/jpeg": "images",
    "image/png": "images",
    "image/gif": "images",
    "image/webp": "images",
    "image/heic": "images",
    "image/tiff": "images",
    "image/bmp": "images",
    "image/svg+xml": "images",
    # audio
    "audio/mpeg": "audio",
    "audio/mp3": "audio",
    "audio/mp4": "audio",
    "audio/x-m4a": "audio",
    "audio/wav": "audio",
    "audio/x-wav": "audio",
    "audio/flac": "audio",
    "audio/ogg": "audio",
    "audio/webm": "audio",
    # video
    "video/mp4": "video",
    "video/quicktime": "video",
    "video/x-msvideo": "video",
    "video/x-matroska": "video",
    "video/webm": "video",
    "video/mpeg": "video",
}

# Extension fallback when MIME is missing or generic (octet-stream).
_EXT_TO_CATEGORY: dict[str, DataCategory] = {
    # documents
    ".pdf": "documents",
    ".docx": "documents",
    ".doc": "documents",
    ".pptx": "documents",
    ".ppt": "documents",
    ".rtf": "documents",
    ".odt": "documents",
    ".txt": "documents",
    ".md": "documents",
    ".html": "documents",
    ".htm": "documents",
    # spreadsheets
    ".csv": "spreadsheets",
    ".tsv": "spreadsheets",
    ".xlsx": "spreadsheets",
    ".xlsm": "spreadsheets",
    ".xls": "spreadsheets",
    ".ods": "spreadsheets",
    # images
    ".jpg": "images",
    ".jpeg": "images",
    ".png": "images",
    ".gif": "images",
    ".webp": "images",
    ".heic": "images",
    ".tiff": "images",
    ".tif": "images",
    ".bmp": "images",
    ".svg": "images",
    # audio
    ".mp3": "audio",
    ".m4a": "audio",
    ".wav": "audio",
    ".flac": "audio",
    ".ogg": "audio",
    ".aac": "audio",
    # video
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mkv": "video",
    ".webm": "video",
    ".mpeg": "video",
    ".mpg": "video",
}


def classify(mime_type: str | None, filename: str | None = None) -> DataCategory:
    """Classify a file into a DataCategory.

    Tries MIME type first, falls back to extension. Anything we can't
    recognize maps to "other" so admins can still register it.
    """
    if mime_type:
        mt = mime_type.lower().split(";", 1)[0].strip()
        if mt in _MIME_TO_CATEGORY:
            return _MIME_TO_CATEGORY[mt]
    if filename:
        ext = Path(filename).suffix.lower()
        if ext in _EXT_TO_CATEGORY:
            return _EXT_TO_CATEGORY[ext]
    return "other"


def is_valid_category(value: str) -> bool:
    return value in ALL_CATEGORIES


def is_valid_mode(category: DataCategory, mode: str) -> bool:
    return mode in ALLOWED_MODES.get(category, ())


def merge_with_defaults(stored: dict | None) -> dict[DataCategory, IngestMode]:
    """Overlay a stored ingest config on the defaults.

    Stored values that aren't valid for their category are silently dropped
    in favor of the default — the PATCH endpoint validates on write so we
    only need defensive reads here.
    """
    merged: dict[DataCategory, IngestMode] = dict(DEFAULT_INGEST_CONFIG)
    if not stored:
        return merged
    for key, value in stored.items():
        if not is_valid_category(key):
            continue
        if not isinstance(value, str) or not is_valid_mode(key, value):  # type: ignore[arg-type]
            continue
        merged[key] = value  # type: ignore[index,assignment]
    return merged


def _normalize_override_path(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"ingest_overrides.{field}: keys must be strings")
    normalized = value.strip().strip("/")
    if not normalized:
        raise ValueError(f"ingest_overrides.{field}: keys must be non-empty")
    if len(normalized) > 1024 or any(ord(ch) < 32 for ch in normalized):
        raise ValueError(
            f"ingest_overrides.{field}: keys must be 1024 printable characters or fewer"
        )
    return normalized


def normalize_ingest_overrides(stored: dict | None) -> dict[str, dict[str, dict[str, str]]]:
    """Return strict, normalized folder/source category overrides.

    Shape stored in ConnectorConfig.config_json:
    {"folders": {"Studies/Interviews": {"documents": "extract"}},
     "sources": {"provider-file-id": {"documents": "off"}}}
    """
    if not stored:
        return {"folders": {}, "sources": {}}
    if not isinstance(stored, dict):
        raise ValueError("ingest_overrides must be an object")

    unknown = set(stored.keys()) - {"folders", "sources"}
    if unknown:
        raise ValueError(f"ingest_overrides: unknown keys {sorted(unknown)}")

    normalized: dict[str, dict[str, dict[str, str]]] = {"folders": {}, "sources": {}}
    for section in ("folders", "sources"):
        section_value = stored.get(section) or {}
        if not isinstance(section_value, dict):
            raise ValueError(f"ingest_overrides.{section} must be an object")
        for raw_path, raw_config in section_value.items():
            path = _normalize_override_path(raw_path, field=section)
            validate_ingest_config(raw_config)
            normalized[section][path] = {
                category: mode
                for category, mode in raw_config.items()
                if isinstance(category, str) and isinstance(mode, str)
            }
    return normalized


def override_only_sources(connector_config: dict | None) -> list[str]:
    """The files a connection ingests when per-file overrides are all that turn any on.

    A connection set up for one or a few files keeps every kind of file off and
    turns those files on by id, so those files are the whole of what it syncs.
    Empty when a kind or a folder override is on, since those can reach files
    the overrides do not name, and when the settings cannot be read.
    """
    cfg = connector_config or {}
    if any(mode != "off" for mode in merge_with_defaults(cfg.get("ingest")).values()):
        return []
    try:
        overrides = normalize_ingest_overrides(cfg.get("ingest_overrides"))
    except ValueError:
        return []
    if any(mode != "off" for modes in overrides["folders"].values() for mode in modes.values()):
        return []
    return sorted(
        source
        for source, modes in overrides["sources"].items()
        if any(mode != "off" for mode in modes.values())
    )


def _folder_ancestors(folder_path: str | None) -> list[str]:
    path = (folder_path or "").strip("/")
    if not path:
        return []
    parts = path.split("/")
    return ["/".join(parts[: idx + 1]) for idx in range(len(parts))]


def effective_ingest_config_for_folder(
    connector_config: dict | None,
    folder_path: str | None,
) -> dict[DataCategory, IngestMode]:
    """Apply the base config plus the nearest matching folder overrides."""
    cfg = connector_config or {}
    effective = merge_with_defaults(cfg.get("ingest"))
    overrides = normalize_ingest_overrides(cfg.get("ingest_overrides"))
    for path in _folder_ancestors(folder_path):
        override = overrides["folders"].get(path)
        if not override:
            continue
        for category, mode in override.items():
            effective[category] = mode  # type: ignore[index,assignment]
    return effective


def resolve_ingest_mode(
    connector_config: dict | None,
    file_info: Any,
    category: DataCategory,
) -> tuple[IngestMode, dict[str, str] | None]:
    """Resolve the mode for one file/category and describe the matching override."""
    cfg = connector_config or {}
    return resolve_ingest_mode_with_overrides(
        merge_with_defaults(cfg.get("ingest")),
        normalize_ingest_overrides(cfg.get("ingest_overrides")),
        file_info,
        category,
    )


def resolve_ingest_mode_with_overrides(
    base_config: dict[DataCategory, IngestMode],
    overrides: dict[str, dict[str, dict[str, str]]],
    file_info: Any,
    category: DataCategory,
) -> tuple[IngestMode, dict[str, str] | None]:
    """Resolve a file/category route using pre-normalized config.

    Folder overrides cascade to descendants; exact source overrides win last.
    The returned route metadata is safe for audit/preview output and contains
    only the override scope/path, never credentials or provider responses.
    """
    effective: dict[DataCategory, IngestMode] = dict(base_config)
    route: dict[str, str] | None = None

    for path in _folder_ancestors(getattr(file_info, "folder_path", None)):
        override = overrides["folders"].get(path)
        if override and category in override:
            effective[category] = override[category]  # type: ignore[index,assignment]
            route = {"scope": "folder", "path": path}

    source_path = str(getattr(file_info, "path", "") or "").strip().strip("/")
    source_override = overrides["sources"].get(source_path)
    if source_override and category in source_override:
        effective[category] = source_override[category]  # type: ignore[index,assignment]
        route = {"scope": "source", "path": source_path}

    return effective.get(category, "off"), route


def validate_ingest_config(cfg: dict) -> None:
    """Raise ValueError if `cfg` contains unknown keys or invalid modes."""
    if not isinstance(cfg, dict):
        raise ValueError("ingest must be an object")
    unknown = set(cfg.keys()) - set(ALL_CATEGORIES)
    if unknown:
        raise ValueError(f"ingest: unknown categories {sorted(unknown)}")
    for category, mode in cfg.items():
        if not isinstance(mode, str) or not is_valid_mode(category, mode):  # type: ignore[arg-type]
            raise ValueError(
                f"ingest.{category}: invalid mode {mode!r} "
                f"(allowed: {sorted(ALLOWED_MODES[category])})"  # type: ignore[index]
            )


def validate_ingest_overrides_config(cfg: dict) -> None:
    """Raise ValueError if folder/source ingest overrides are malformed."""
    normalize_ingest_overrides(cfg)
