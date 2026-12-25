"""Canonical payload serialization for spatial snapshot relationships."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.models.knowledge.entities import EntityRelationship


def relationship_payload(row: EntityRelationship) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "from_entity_id": str(row.from_entity_id),
        "to_entity_id": str(row.to_entity_id),
        "relationship_type": row.relationship_type,
        "properties": dict(row.properties or {}),
        "valid_from": _aware(row.valid_from).isoformat() if row.valid_from else None,
        "valid_to": _aware(row.valid_to).isoformat() if row.valid_to else None,
        "projection_run_id": str(row.projection_run_id) if row.projection_run_id else None,
        "source_asset_kind": row.source_asset_kind,
        "source_asset_id": str(row.source_asset_id) if row.source_asset_id else None,
        "source_materialization_id": (
            str(row.source_materialization_id) if row.source_materialization_id else None
        ),
        "source_locator": row.source_locator,
        "output_locator": row.output_locator,
        "projector_id": row.projector_id,
        "write_scope": row.write_scope,
        "confidence": row.confidence,
        "review_status": row.review_status,
    }


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


__all__ = ["relationship_payload"]
