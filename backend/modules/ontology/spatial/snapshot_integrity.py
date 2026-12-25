"""Canonical hashing and row-to-payload integrity checks for world snapshots."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from backend.models.knowledge.site_models import SpatialWorldSnapshot


def serialize_spatial_world_snapshot(payload: dict[str, Any]) -> bytes:
    """Return the complete canonical bytes used for storage-boundary verification."""

    return json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def spatial_world_snapshot_hash(payload: dict[str, Any]) -> str:
    """Return the canonical SHA-256 used to verify a stored world snapshot."""

    return hashlib.sha256(serialize_spatial_world_snapshot(payload)).hexdigest()


def verify_spatial_world_snapshot(snapshot: SpatialWorldSnapshot) -> bool:
    """Reject payload or scope metadata that changed after capture."""

    payload = snapshot.snapshot
    try:
        entities = payload["entities"]
        relationships = payload["relationships"]
        site_model = payload["site_model"]
        return bool(
            isinstance(entities, list)
            and isinstance(relationships, list)
            and isinstance(site_model, dict)
            and snapshot.content_hash == spatial_world_snapshot_hash(payload)
            and payload["schema_version"] == snapshot.schema_version
            and payload["captured_at"] == _aware(snapshot.captured_at).isoformat()
            and payload["captured_by"] == _uuid_string(snapshot.captured_by)
            and payload["source_operation_run_id"] == _uuid_string(snapshot.source_operation_run_id)
            and payload["label"] == snapshot.label
            and payload["tenant_id"] == _uuid_string(snapshot.tenant_id)
            and payload["project_id"] == str(snapshot.project_id)
            and payload["project_branch_id"] == _uuid_string(snapshot.project_branch_id)
            and site_model["id"] == str(snapshot.site_model_id)
            and len(entities) == snapshot.entity_count
            and len(relationships) == snapshot.relationship_count
        )
    except (KeyError, TypeError, ValueError):
        return False


def _aware(value: datetime) -> datetime:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc)


def _uuid_string(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


__all__ = [
    "serialize_spatial_world_snapshot",
    "spatial_world_snapshot_hash",
    "verify_spatial_world_snapshot",
]
