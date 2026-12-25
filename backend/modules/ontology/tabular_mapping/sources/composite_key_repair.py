"""Operator-safe repairs for source-defined tabular composite keys."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Sequence

from sqlmodel import Session, col, select

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contract_for_mapping,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    compile_tabular_source_identity_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    _normalize_key,
    entity_unique_composite_key_specs,
)


class CompositeKeyRepairError(InvalidResolutionContractError):
    """Raised when a tabular composite-key repair is unsafe or invalid."""


def apply_source_defined_composite_key_disambiguators(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    property_paths: Sequence[list[str] | str],
    key_name: str | None = None,
    actor_id: uuid.UUID | None = None,
    dry_run: bool = False,
    sync_contract: bool = True,
) -> dict[str, Any]:
    """Append declared source properties to a mapping's entity-unique composite key.

    This is intentionally source-agnostic. The caller supplies property paths
    surfaced by diagnostics or an operator; this function only verifies that the
    paths are declared by the tabular mapping and that the resulting source
    identity definition compiles.
    """

    mapping = _load_mapping(
        session,
        mapping_id=mapping_id,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    config = dict(mapping.mapping_config or {})
    compiled = compile_tabular_source_identity_contract(
        mapping_config=config,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    if compiled is None:
        raise CompositeKeyRepairError("mapping does not declare a source-defined composite key")

    key_specs = entity_unique_composite_key_specs(_ContractShape(compiled.composite_key_config))
    selected_key = _select_key(key_specs, key_name=key_name)
    normalized_paths = [_normalize_property_path(path) for path in property_paths]
    if not normalized_paths:
        raise CompositeKeyRepairError("at least one disambiguating property path is required")
    _validate_declared_property_paths(config, normalized_paths)

    before_components = list(selected_key["components"])
    components = [dict(component) for component in before_components]
    added_paths: list[list[str]] = []
    existing = {_component_key(component) for component in components}
    for path in normalized_paths:
        component = {"kind": "property", "path": path}
        component_key = _component_key(component)
        if component_key in existing:
            continue
        components.append(component)
        existing.add(component_key)
        added_paths.append(path)
    if not added_paths:
        return {
            "status": "already_present",
            "mapping_id": str(mapping.id),
            "datatable_id": str(mapping.datatable_id),
            "entity_type": compiled.entity_type_name,
            "composite_key": selected_key["name"],
            "property_paths": normalized_paths,
            "dry_run": dry_run,
        }

    repaired_config = _with_repaired_composite_key(
        config=config,
        compiled_keys=key_specs,
        selected_key_name=str(selected_key["name"]),
        repaired_components=components,
        added_paths=added_paths,
        actor_id=actor_id,
    )
    repaired = compile_tabular_source_identity_contract(
        mapping_config=repaired_config,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    if repaired is None:
        raise CompositeKeyRepairError("repaired source identity definition did not compile")

    result: dict[str, Any] = {
        "status": "dry_run" if dry_run else "repaired",
        "mapping_id": str(mapping.id),
        "datatable_id": str(mapping.datatable_id),
        "entity_type": repaired.entity_type_name,
        "composite_key": selected_key["name"],
        "added_property_paths": added_paths,
        "before_component_count": len(before_components),
        "after_component_count": len(components),
        "dry_run": dry_run,
    }
    if dry_run:
        return result

    mapping.mapping_config = repaired_config
    session.add(mapping)
    session.flush()
    if sync_contract:
        contract = ensure_source_defined_resolution_contract_for_mapping(
            session,
            mapping=mapping,
            tenant_id=tenant_id,
            actor_id=actor_id,
        )
        if contract is not None:
            result["contract"] = {
                "id": str(contract.id),
                "version": contract.version,
                "entity_type": contract.entity_type_name,
            }
    return result


class _ContractShape:
    def __init__(self, composite_key_config: dict[str, Any]) -> None:
        self.composite_key_config = composite_key_config


def _load_mapping(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> TabularOntologyMapping:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.id) == mapping_id)
        .where(col(TabularOntologyMapping.status) == "active")
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    if project_id is not None:
        stmt = stmt.where(col(TabularOntologyMapping.project_id) == project_id)
    mapping = session.exec(stmt).one_or_none()
    if mapping is None:
        raise CompositeKeyRepairError("active tabular ontology mapping not found")
    return mapping


def _select_key(
    key_specs: list[dict[str, Any]],
    *,
    key_name: str | None,
) -> dict[str, Any]:
    if not key_specs:
        raise CompositeKeyRepairError("source identity definition has no entity-unique key")
    if key_name is None:
        if len(key_specs) != 1:
            raise CompositeKeyRepairError("key_name is required when multiple keys are declared")
        return key_specs[0]
    normalized = _normalize_key(key_name)
    for spec in key_specs:
        if spec["name"] == normalized:
            return spec
    raise CompositeKeyRepairError(f"entity-unique composite key {key_name!r} was not found")


def _validate_declared_property_paths(
    config: dict[str, Any],
    paths: list[list[str]],
) -> None:
    allowed = {_path_key(path) for path in _declared_property_paths(config)}
    missing = [path for path in paths if _path_key(path) not in allowed]
    if missing:
        rendered = ", ".join(".".join(path) for path in missing)
        raise CompositeKeyRepairError(
            f"disambiguating property paths must be declared by property_mappings: {rendered}"
        )


def _declared_property_paths(config: dict[str, Any]) -> list[list[str]]:
    paths: list[list[str]] = []
    for item in config.get("property_mappings") or []:
        if not isinstance(item, dict):
            continue
        raw_property = str(item.get("property") or "").strip()
        if raw_property:
            paths.append(_normalize_property_path(raw_property))
    return paths


def _with_repaired_composite_key(
    *,
    config: dict[str, Any],
    compiled_keys: list[dict[str, Any]],
    selected_key_name: str,
    repaired_components: list[dict[str, Any]],
    added_paths: list[list[str]],
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    identity_resolution = dict(config.get("identity_resolution") or {})
    repaired_keys: list[dict[str, Any]] = []
    for key in compiled_keys:
        is_selected = key["name"] == selected_key_name
        components = repaired_components if is_selected else key["components"]
        source = dict(key.get("source") or {})
        if is_selected:
            source["repair_kind"] = "source_defined_composite_key_disambiguator"
        repaired_keys.append(
            {
                "name": key["name"],
                "role": key.get("role") or "entity_unique",
                "components": components,
                "source": source,
            }
        )
    history = list(identity_resolution.get("repair_history") or [])
    history.append(
        {
            "kind": "source_defined_composite_key_disambiguator",
            "composite_key": selected_key_name,
            "property_paths": added_paths,
            "actor_id": str(actor_id) if actor_id is not None else None,
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    identity_resolution["composite_keys"] = repaired_keys
    identity_resolution["repair_history"] = history[-20:]
    return {**config, "identity_resolution": identity_resolution}


def _normalize_property_path(path: list[str] | str) -> list[str]:
    if isinstance(path, str):
        parts = [part.strip() for part in path.split(".")]
    elif isinstance(path, list):
        parts = [str(part).strip() for part in path]
    else:
        parts = []
    normalized = [part for part in parts if part]
    if not normalized:
        raise CompositeKeyRepairError("property path cannot be empty")
    return normalized


def _component_key(component: dict[str, Any]) -> tuple[Any, ...]:
    kind = str(component.get("kind") or "")
    if kind in {"property", "source_locator"}:
        return (kind, _path_key(_normalize_property_path(component.get("path") or [])))
    if kind == "identifier":
        return (kind, str(component.get("namespace") or ""))
    return (kind,)


def _path_key(path: list[str]) -> tuple[str, ...]:
    return tuple(path)
