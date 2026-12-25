"""Utility helpers for ontology asset contracts."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.types import (
    _CONTRACT_MODE_METADATA_KEY,
    CONTRACT_ALLOWED_ENTITY_TYPES_METADATA_KEY,
    CONTRACT_ALLOWED_RELATIONSHIP_TYPES_METADATA_KEY,
    CONTRACT_MODE_DISABLED,
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    CONTRACT_MODE_ENTITIES_ONLY,
    OntologyContractMode,
)
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)


def _load_projection_policy_row(
    session: Session,
    row_id: uuid.UUID | None,
) -> OntologyProjectionPolicy | None:
    if row_id is None:
        return None
    return session.get(OntologyProjectionPolicy, row_id)


def _contract_mode_from_policy_row(
    row: OntologyProjectionPolicy | None,
) -> OntologyContractMode | None:
    raw = (row.metadata_json or {}).get(_CONTRACT_MODE_METADATA_KEY) if row is not None else None
    if raw in {
        CONTRACT_MODE_DISABLED,
        CONTRACT_MODE_ENTITIES_ONLY,
        CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    }:
        return raw  # type: ignore[return-value]
    return None


def _contract_allowed_types_from_policy_row(
    row: OntologyProjectionPolicy | None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    metadata = row.metadata_json if row is not None and isinstance(row.metadata_json, dict) else {}
    return (
        _normalize_contract_type_list(
            metadata.get(CONTRACT_ALLOWED_ENTITY_TYPES_METADATA_KEY)
        ),
        _normalize_contract_type_list(
            metadata.get(CONTRACT_ALLOWED_RELATIONSHIP_TYPES_METADATA_KEY)
        ),
    )


def _normalize_contract_type_list(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    values: list[str] = []
    for item in raw:
        value = str(item or "").strip().lower()
        if value and value not in values:
            values.append(value)
    return tuple(values)


def _asset_kind_from_event(event: DomainEvent) -> AssetKind:
    return AssetKind(str(event.asset_kind or (event.payload or {}).get("target_asset_kind")))


def _default_target_asset_key(source_kind: AssetKind) -> str:
    if source_kind == AssetKind.DOCUMENT:
        return "entities"
    return "tabular_ontology"


def _optional_uuid(value: object) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _is_deactivated_unreadable_mapping(mapping: TabularOntologyMapping) -> bool:
    """True when a mapping was deactivated because its source became unreadable."""

    source_health = (mapping.mapping_config or {}).get(SOURCE_HEALTH_METADATA_KEY)
    if not isinstance(source_health, dict):
        return False
    return (
        source_health.get("status") == "unreadable"
        and source_health.get("action") == "deactivated_unreadable_source"
    )


def _tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


def _project_tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(or_(col(model.tenant_id) == tenant_id, col(model.tenant_id).is_(None)))


__all__ = [
    "_asset_kind_from_event",
    "_contract_allowed_types_from_policy_row",
    "_contract_mode_from_policy_row",
    "_default_target_asset_key",
    "_is_deactivated_unreadable_mapping",
    "_load_projection_policy_row",
    "_optional_uuid",
    "_project_tenant_filter",
    "_tenant_filter",
]
