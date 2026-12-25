"""Helper functions for transform lineage emission."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.transforms.errors import TransformAccessRefreshing
from backend.core.transforms.lineage.types import _coerce_kind
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind, get_kind
from backend.modules.permissions.data_access.record_holds import asset_held

logger = logging.getLogger(__name__)


def _operation_metadata(transform: Transform) -> dict[str, str]:
    import hashlib
    import json

    operation_config = transform.operation_config or {}
    encoded = json.dumps(operation_config, sort_keys=True, separators=(",", ":"), default=str)
    return {
        "transform_operation_kind": transform.operation_kind,
        "operation_config_hash": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
    }


def _declared_input_ref(
    transform: Transform,
    entry: dict[str, Any],
) -> tuple[AssetKind, uuid.UUID, dict[str, Any]] | None:
    input_kind = _coerce_kind(entry.get("kind"))
    if input_kind is None:
        logger.warning(
            "transform %s input has unrecognized kind=%r; skipping",
            transform.id,
            entry.get("kind"),
        )
        return None
    raw_id = entry.get("id")
    try:
        input_id = uuid.UUID(str(raw_id))
    except (TypeError, ValueError):
        logger.warning(
            "transform %s input has malformed id=%r; skipping",
            transform.id,
            raw_id,
        )
        return None
    return input_kind, input_id, {}


def _resolved_input_ref(asset: Any) -> tuple[AssetKind, uuid.UUID, dict[str, Any]] | None:
    raw_kind = getattr(asset, "kind", None)
    raw_id = getattr(asset, "id", None)
    input_kind = _coerce_kind(raw_kind)
    if input_kind is None:
        return None
    try:
        input_id = uuid.UUID(str(raw_id))
    except (TypeError, ValueError):
        return None
    metadata = getattr(asset, "metadata", None)
    if not isinstance(metadata, dict):
        metadata = {}
    return input_kind, input_id, metadata


def _normalize_materialization_context(
    materialization_context: dict[str, Any] | None,
) -> dict[str, Any]:
    if not materialization_context:
        return {}
    normalized: dict[str, Any] = {}
    for key, value in materialization_context.items():
        if value is None:
            continue
        if isinstance(value, uuid.UUID):
            normalized[str(key)] = str(value)
        else:
            normalized[str(key)] = value
    return normalized


def _context_uuid(context: dict[str, Any], key: str) -> uuid.UUID | None:
    raw = context.get(key)
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _emitter_from_materialization_context(
    materialization_context: dict[str, Any],
) -> EmitterEnvelope:
    if not materialization_context:
        return EmitterEnvelope(
            emitter_kind=EMITTER_KIND_SYSTEM,
            tool_name="transform_materialization",
            extra={"materialization_context_present": False},
        )
    return EmitterEnvelope(
        emitter_kind=EMITTER_KIND_SYSTEM,
        user_id=_context_uuid(materialization_context, "trigger_actor_id"),
        run_id=_context_uuid(materialization_context, "managed_pipeline_run_id"),
        tool_name="transform_materialization",
        extra=dict(materialization_context),
    )


def _source_asset_in_project(
    session: Session,
    kind: AssetKind,
    asset_id: uuid.UUID,
    transform: Transform,
) -> bool:
    info = get_kind(kind)
    if not info.is_project_scoped:
        return True
    asset = session.get(info.model_loader(), asset_id)
    if asset is None and asset_held(session, kind, [asset_id]):
        # Hidden, not gone: skipping it would commit the run without this
        # source's lineage edge.
        raise TransformAccessRefreshing(
            "A source of this transform is hidden while project access updates. "
            "Run it again once the update finishes."
        )
    if asset is None or getattr(asset, "project_id", None) != transform.project_id:
        logger.warning(
            "transform %s lineage source %s/%s is not in project %s; skipping",
            transform.id,
            kind.value,
            asset_id,
            transform.project_id,
        )
        return False
    return True


__all__ = [
    "_declared_input_ref",
    "_emitter_from_materialization_context",
    "_normalize_materialization_context",
    "_operation_metadata",
    "_resolved_input_ref",
    "_source_asset_in_project",
]
