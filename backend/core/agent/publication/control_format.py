from __future__ import annotations

import uuid
from typing import Any, Literal, get_args

from backend.models.publishing import PublicationSourceType, PublicationVisibility, PublishedDataset

SOURCE_TYPES = set(get_args(PublicationSourceType))
VISIBILITIES = set(get_args(PublicationVisibility))
LIST_LIMIT_DEFAULT = 20
LIST_LIMIT_MAX = 100


def summary(row: PublishedDataset, *, descendant_count: int | None = None) -> dict[str, Any]:
    payload = row.payload or {}
    data = {
        "id": str(row.id),
        "label": row.label,
        "description": row.description,
        "source_type": row.source_type,
        "source_id": str(row.source_id) if row.source_id else None,
        "source_name": row.source_name_at_publish,
        "visibility": row.visibility,
        "published_at": row.created_at.isoformat() if row.created_at else None,
        "published_by": str(row.published_by),
        "pinned_asset_version_id": (
            str(row.pinned_asset_version_id) if row.pinned_asset_version_id else None
        ),
        "pinned_asset_kind": row.pinned_asset_kind,
        "schema_version": row.schema_version,
        "payload_version": payload.get("version"),
        "payload_run": payload.get("run"),
        "payload_output": payload.get("output"),
    }
    if descendant_count is not None:
        data["descendant_count"] = descendant_count
    return data


def payload_summary(payload: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in (
        "display_name",
        "name",
        "title",
        "source_type",
        "source_kind",
        "version",
        "run",
        "output",
        "data_tables",
        "state_json",
        "content_format",
    ):
        if key not in payload:
            continue
        value = payload[key]
        if key == "data_tables" and isinstance(value, list):
            out[key] = {
                "count": len(value),
                "items": value[:10],
            }
        elif key == "state_json" and isinstance(value, dict):
            out[key] = {"keys": sorted(value.keys())}
        else:
            out[key] = value
    return out


def limit(raw: Any) -> int:
    try:
        value = int(raw) if raw is not None else LIST_LIMIT_DEFAULT
    except (TypeError, ValueError):
        return LIST_LIMIT_DEFAULT
    return max(1, min(value, LIST_LIMIT_MAX))


def optional_source_type(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    return required_source_type(raw)


def required_source_type(raw: Any) -> str:
    if isinstance(raw, str):
        raw = raw.strip().lower()
    if not isinstance(raw, str) or raw not in SOURCE_TYPES:
        raise ValueError(f"source_type is required and must be one of {sorted(SOURCE_TYPES)}")
    return raw


def visibility(raw: Any) -> Literal["personal", "org"]:
    if raw is None or raw == "":
        return "personal"
    if raw not in VISIBILITIES:
        raise ValueError("visibility must be personal or org")
    return raw


def required_uuid(raw: Any, field: str) -> uuid.UUID:
    if raw is None:
        raise ValueError(f"{field} is required")
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ValueError(f"{field} must be a UUID") from exc


def optional_uuid(raw: Any) -> uuid.UUID | None:
    if raw in (None, ""):
        return None
    return required_uuid(raw, "UUID field")


def required_text(raw: Any, field: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{field} is required")
    return raw.strip()


def optional_text(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("description must be a string")
    trimmed = raw.strip()
    return trimmed or None
