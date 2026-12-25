"""Shared SQL fragment builders for network projection coverage/integrity checks."""

from __future__ import annotations

from typing import Any

from backend.core.network.projections import (
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
)


def _projection_node_coverage_params(
    *,
    projection_id: Any | None,
    active_revision_id: Any | None = None,
    excluded_entity_types: tuple[str, ...] = (),
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "projection_id": projection_id,
        "active_revision_id": active_revision_id,
        "excluded_entity_types": list(excluded_entity_types),
    }
    for index, prefix in enumerate(NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES):
        params[f"excluded_prefix_{index}"] = prefix
    return params


def _projection_entity_eligible_sql(alias: str) -> str:
    clauses: list[str] = []
    if NETWORK_GRAPH_PROJECTION_ENTITY_TYPES:
        allowlist = ", ".join(
            f"'{entity_type}'" for entity_type in NETWORK_GRAPH_PROJECTION_ENTITY_TYPES
        )
        clauses.append(f"{alias}.entity_type IN ({allowlist})")
    else:
        clauses.append("TRUE")
    # Excluded types (static exclusions unioned with the project's non-world
    # stratum names) arrive as a bound array so the audit matches exactly what
    # the projection materializes. Empty array -> keeps every type.
    clauses.append(f"NOT ({alias}.entity_type = ANY(CAST(:excluded_entity_types AS text[])))")
    for index, _prefix in enumerate(NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES):
        clauses.append(f"{alias}.entity_type NOT LIKE :excluded_prefix_{index} || '%'")
    return "(" + " AND ".join(clauses) + ")"


__all__ = [
    "_projection_node_coverage_params",
    "_projection_entity_eligible_sql",
]
