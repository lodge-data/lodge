"""Shadow connector detection helpers for admin connector previews."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, select

from backend.api.admin_connector_preview.contracts import PreviewRequest, ShadowWarning
from backend.core.connectors.sources.base import Source
from backend.models.connectors.configs import ConnectorConfig


def _shadow_warning(
    source_cls: type[Source], session: Session, body: PreviewRequest, *, project_id: uuid.UUID
) -> Optional[ShadowWarning]:
    scope_fields = list(getattr(source_cls, "SCOPE_FIELDS", []) or [])
    if not scope_fields:
        return None
    new_scope = _scope_signature(body.config_json, scope_fields)
    if not new_scope:
        return None
    candidates = session.exec(
        select(ConnectorConfig)
        .where(ConnectorConfig.project_id == project_id)
        .where(ConnectorConfig.connector_type == body.connector_type)
    ).all()
    for existing in candidates:
        if existing.id == body.connector_id:
            continue
        existing_scope = _scope_signature(existing.config_json or {}, scope_fields)
        if not existing_scope:
            continue
        if existing_scope == new_scope:
            return ShadowWarning(
                existing_connector_id=existing.id,
                existing_connector_name=existing.display_name or existing.connector_type,
                overlap="identical",
            )
        if _has_overlap(existing_scope, new_scope):
            return ShadowWarning(
                existing_connector_id=existing.id,
                existing_connector_name=existing.display_name or existing.connector_type,
                overlap="partial",
            )
    return None


def _scope_signature(config: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    snapshot: dict[str, Any] = {}
    for field in fields:
        value = config.get(field)
        if isinstance(value, list):
            snapshot[field] = sorted(str(v) for v in value)
        elif value is None:
            continue
        else:
            snapshot[field] = value
    return snapshot


def _has_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a.keys() != b.keys():
        return False
    for key in a:
        av, bv = a[key], b[key]
        if isinstance(av, list) and isinstance(bv, list):
            if not (set(av) & set(bv)):
                return False
        elif av != bv:
            return False
    return True
