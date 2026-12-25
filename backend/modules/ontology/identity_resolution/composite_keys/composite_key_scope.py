"""Source scoping for composite-key SQL over canonical entities."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.modules.ontology.identity_resolution.types import (
    COMPOSITE_KEY_SCOPE_PROJECT,
    InvalidResolutionContractError,
    _normalize_key,
)


def entity_where_sql(spec: dict[str, Any], params: dict[str, Any]) -> str:
    """The live entities a key reads, as the run's branch scope sees them.

    Another branch's copies never count: they would pair with nothing here, yet
    read as duplicates with differing payloads and trip the activation gates.
    """

    params.update(branch_scope_sql_params())
    predicates = [
        "e.project_id = :project_id",
        _tenant_predicate_sql("e"),
        "(:entity_type_name = '*' OR e.entity_type = :entity_type_name)",
        "e.archived_at IS NULL",
        branch_overlay_predicate_sql("e", table="entities", resource_kind="entity"),
        *_source_scope_predicates(spec, params),
    ]
    return "\n              AND ".join(predicates)


def _source_scope_predicates(spec: dict[str, Any], params: dict[str, Any]) -> list[str]:
    # Project-scoped keys identify an entity by value across every source, so the
    # per-source predicates (which would confine matching to one table) are
    # intentionally skipped even though the key retains its source provenance.
    if _normalize_key(str(spec.get("scope") or "")) == COMPOSITE_KEY_SCOPE_PROJECT:
        return []
    source = spec.get("source")
    if not isinstance(source, dict):
        return []
    source_kind = str(source.get("kind") or "").strip().lower()
    if source_kind != "tabular_mapping":
        return []
    datatable_id = source.get("datatable_id")
    if not datatable_id:
        return []
    try:
        params["source_scope_asset_id"] = uuid.UUID(str(datatable_id))
    except (TypeError, ValueError) as exc:
        raise InvalidResolutionContractError(
            "tabular_mapping composite key source datatable_id must be a UUID"
        ) from exc
    predicates = ["e.source_asset_id = :source_scope_asset_id"]
    mapping_id = source.get("mapping_id")
    if mapping_id:
        try:
            params["source_scope_mapping_id"] = str(uuid.UUID(str(mapping_id)))
        except (TypeError, ValueError) as exc:
            raise InvalidResolutionContractError(
                "tabular_mapping composite key source mapping_id must be a UUID"
            ) from exc
        predicates.append(
            "("
            "e.properties::jsonb #>> '{_tabular,mapping_id}' = :source_scope_mapping_id "
            "OR e.properties::jsonb #>> '{_tabular,mapping_id}' IS NULL"
            ")"
        )
    return predicates


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"
