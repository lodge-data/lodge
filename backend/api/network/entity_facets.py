"""Projection-backed entity neighbor and facet helpers for network routes."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_values.scope import visible_property_sql
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.record_admission import required_operations
from backend.modules.permissions.data_access.rules import AccessOperation

_MAX_FACET_VALUES = 50
_MAX_FACET_KEYS = 100

#: Same bound and rationale as
#: ``backend.modules.ontology.property_values.facets._LIVE_STATEMENT_TIMEOUT_MS``:
#: this aggregates the same typed sidecar (just scoped to one materialized
#: projection's nodes rather than the whole project), and a large projection
#: must degrade a request rather than hold a connection.
_LIVE_STATEMENT_TIMEOUT_MS = 3_000


class FacetList(list):
    """A ``list[dict]`` of facet specs that also carries a partial marker.

    Plain-list shape keeps every existing caller working unchanged
    (including tests that do ``next(row for row in projected ...)``);
    ``partial`` is additive and read with ``getattr(result, "partial", False)``
    at the one call site (``backend/api/network/entities.py``) that surfaces it.
    """

    partial: bool = False


_ADJACENT_ENTITY_IDS_SQL = (
    "SELECT to_entity_id FROM network_graph_projection_edges "
    "WHERE projection_id = :projection_id AND from_entity_id = :entity_id "
    "UNION ALL SELECT from_entity_id FROM network_graph_projection_edges "
    "WHERE projection_id = :projection_id AND to_entity_id = :entity_id "
    "UNION ALL SELECT CAST(:entity_id AS uuid)"
)
_ADJACENT_RELATIONSHIP_IDS_SQL = (
    "SELECT relationship_id FROM network_graph_projection_edges "
    "WHERE projection_id = :projection_id AND from_entity_id = :entity_id "
    "UNION ALL SELECT relationship_id FROM network_graph_projection_edges "
    "WHERE projection_id = :projection_id AND to_entity_id = :entity_id"
)


def _adjacency_admission(operation: AccessOperation) -> tuple[str, dict[str, object]]:
    """Predicates on ``edge``/``other_entity_id`` admitting ``operation``.

    The centre entity is a candidate too: an edge listing is a statement about
    it, so a centre refused for the operation admits no edge.
    """
    entities, entity_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="other_entity_id",
        candidate_ids_sql=_ADJACENT_ENTITY_IDS_SQL,
        operation=operation,
        prefix="neighbor_entity",
    )
    centre, centre_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="centre_entity_id",
        candidate_ids_sql=_ADJACENT_ENTITY_IDS_SQL,
        operation=operation,
        prefix="centre_entity",
    )
    relationships, relationship_params = operation_admitted_sql(
        kind=AssetKind.RELATIONSHIP,
        id_sql="relationship_id",
        candidate_ids_sql=_ADJACENT_RELATIONSHIP_IDS_SQL,
        operation=operation,
        prefix="neighbor_relationship",
    )
    return (
        f"{entities} AND {centre} AND {relationships}",
        {**entity_params, **centre_params, **relationship_params},
    )


_ADJACENT_EDGES_CTE = """
    adjacent_edges AS (
        SELECT edge.relationship_id, edge.relationship_type, edge.lod_rank,
               edge.from_entity_id AS centre_entity_id,
               edge.to_entity_id AS other_entity_id
        FROM network_graph_projection_edges edge
        WHERE edge.projection_id = :projection_id
          AND edge.from_entity_id = :entity_id
        UNION ALL
        SELECT edge.relationship_id, edge.relationship_type, edge.lod_rank,
               edge.to_entity_id AS centre_entity_id,
               edge.from_entity_id AS other_entity_id
        FROM network_graph_projection_edges edge
        WHERE edge.projection_id = :projection_id
          AND edge.to_entity_id = :entity_id
    )
"""


def projected_neighbor_type_counts(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_id: uuid.UUID,
) -> dict[str, Any]:
    """Relationship-type counts around one entity from projection rows.

    Counted over the edges row-level security returns, without the edges, the
    neighbours and the centre whose requirements refuse ``aggregate``.
    """

    admitted, admission_params = _adjacency_admission("aggregate")
    rows = session.execute(
        text(
            f"""
            WITH {_ADJACENT_EDGES_CTE}
            SELECT relationship_type, count(*)::bigint AS edge_count
            FROM adjacent_edges
            WHERE {admitted}
            GROUP BY relationship_type
            ORDER BY relationship_type
            """
        ),
        {
            "projection_id": projection.id,
            "project_id": projection.project_id,
            "entity_id": entity_id,
            **admission_params,
        },
    ).all()
    type_counts = {str(row.relationship_type): int(row.edge_count) for row in rows}
    return {
        "relationship_types": type_counts,
        "total": sum(type_counts.values()),
        "source": "network_graph_projection",
    }


def projected_neighbor_entity_ids(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_id: uuid.UUID,
    limit: int,
) -> dict[str, Any]:
    """Adjacent projected entity ids for one entity, most important first.

    Row-level security leaves out neighbours and edges the caller cannot read; a
    public read also leaves out what ``embed`` refuses, before the limit.
    """

    admitted, admission_params = _adjacency_admission("read")
    rows = session.execute(
        text(
            f"""
            WITH {_ADJACENT_EDGES_CTE}
            SELECT other_entity_id, min(lod_rank) AS lod_rank
            FROM adjacent_edges
            WHERE other_entity_id <> :entity_id AND {admitted}
            GROUP BY other_entity_id
            ORDER BY lod_rank ASC, other_entity_id ASC
            LIMIT :row_limit
            """
        ),
        {
            "projection_id": projection.id,
            "project_id": projection.project_id,
            "entity_id": entity_id,
            "row_limit": limit + 1,
            **admission_params,
        },
    ).all()
    entity_ids = [str(row.other_entity_id) for row in rows[:limit]]
    return {
        "entity_ids": entity_ids,
        "total": len(entity_ids) + (1 if len(rows) > limit else 0),
        "returned": len(entity_ids),
        "limit": limit,
        "has_more": len(rows) > limit,
        "source": "network_graph_projection",
    }


# Shared scope for both facet queries: typed sidecar rows of the projection's
# visible entities. Row-level security leaves out entities and protected values
# the caller cannot read. ``aggregate`` refusals are asked once per statement over
# the projection's entities: a whole-entity refusal removes the entity, a field
# refusal removes that property's values. A facet's labels are the values and a
# range facet's bounds are two of them, so nothing refused is partially counted.
_FACET_SCOPE_CTE = """
    refused AS MATERIALIZED (
        SELECT denied.target_id, denied.property_name
        -- A project whose graph is unrestricted refuses nothing; skip the probe.
        FROM unnest(CASE WHEN lodge_project_has_graph_restrictions(:project_id)
                         THEN CAST(:facet_operations AS text[])
                         ELSE CAST('{{}}' AS text[]) END) AS facet_operation,
        LATERAL lodge_denied_access_operations(
            :project_id, 'entity',
            ARRAY(SELECT entity_id FROM network_graph_projection_nodes
                  WHERE projection_id = :projection_id),
            facet_operation
        ) AS denied
    ),
    scoped AS (
        SELECT
            pv.property_name,
            pv.value_type,
            pv.value_text,
            pv.value_number,
            pv.value_date
        FROM network_graph_projection_nodes node
        JOIN entities entity ON entity.id = node.entity_id
        JOIN ontology_property_values pv ON pv.entity_id = entity.id
        WHERE node.projection_id = :projection_id
          AND {property_branch_guard}
          AND pv.project_id = :project_id
          AND (
            (:tenant_id IS NULL AND pv.tenant_id IS NULL)
            OR pv.tenant_id = :tenant_id
          )
          AND entity.project_id = :project_id
          AND entity.archived_at IS NULL
          AND (
            (:tenant_id IS NULL AND entity.tenant_id IS NULL)
            OR entity.tenant_id = :tenant_id
          )
          AND (:entity_type IS NULL OR entity.entity_type = :entity_type)
          AND NOT EXISTS (
            SELECT 1 FROM refused
            WHERE refused.target_id = entity.id
              AND refused.property_name IN ('', pv.property_name)
          )
    )
"""


def projected_property_facets(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_type: str | None,
    statement_timeout_ms: int = _LIVE_STATEMENT_TIMEOUT_MS,
) -> list[dict[str, Any]]:
    """Return typed facet specs for projected nodes from the typed sidecar.

    Strings/enums/booleans become ``multi`` facets (bounded value counts),
    numbers become ``range`` (min/max of ``value_number``) and dates become
    ``daterange`` (min/max of ``value_date``). The facet vocabulary is the
    curated one: only keys with a canonical property definition have typed
    sidecar rows.

    Each aggregate runs under ``statement_timeout_ms``. If the key-discovery
    query times out, the whole result is empty with ``partial=True`` (there
    is no key list to report yet). If only the value-count query times out,
    every ``multi`` facet already found keeps its key/kind/empty ``values``
    and gets ``"pending": True`` instead of a silently-empty vocabulary.
    """

    params: dict[str, Any] = {
        "projection_id": projection.id,
        "project_id": projection.project_id,
        "tenant_id": projection.tenant_id,
        "entity_type": entity_type,
        "facet_operations": list(required_operations("aggregate")),
        "max_facet_values": _MAX_FACET_VALUES,
        "max_facet_keys": _MAX_FACET_KEYS,
    }
    branch_guard, branch_params = visible_property_sql("pv")
    params.update(branch_params)
    facet_scope = _FACET_SCOPE_CTE.format(property_branch_guard=branch_guard)
    from sqlalchemy.exc import OperationalError

    from backend.modules.project_branches.main_references import (
        bounded_statement,
        is_statement_timeout,
    )

    facets: FacetList = FacetList()
    try:
        with bounded_statement(session, statement_timeout_ms):
            key_rows = session.execute(
                text(
                    f"""
                    WITH {facet_scope}
                    SELECT
                        property_name,
                        CASE
                            WHEN value_type = 'number' THEN 'range'
                            WHEN value_type = 'date' THEN 'daterange'
                            ELSE 'multi'
                        END AS kind,
                        min(value_number) AS min_number,
                        max(value_number) AS max_number,
                        min(value_date) AS min_date,
                        max(value_date) AS max_date
                    FROM scoped
                    GROUP BY property_name, kind
                    ORDER BY property_name
                    LIMIT :max_facet_keys
                    """
                ),
                params,
            ).all()
    except OperationalError as exc:
        if not is_statement_timeout(exc):
            raise
        facets.partial = True
        return facets
    multi_specs: dict[str, dict[str, Any]] = {}
    for row in key_rows:
        key = str(row.property_name)
        kind = str(row.kind)
        if kind == "range":
            facets.append(
                {
                    "key": key,
                    "kind": "range",
                    "min": float(row.min_number) if row.min_number is not None else None,
                    "max": float(row.max_number) if row.max_number is not None else None,
                }
            )
        elif kind == "daterange":
            facets.append(
                {
                    "key": key,
                    "kind": "daterange",
                    "min": row.min_date.isoformat() if row.min_date is not None else None,
                    "max": row.max_date.isoformat() if row.max_date is not None else None,
                }
            )
        else:
            spec: dict[str, Any] = {"key": key, "kind": "multi", "values": []}
            multi_specs[key] = spec
            facets.append(spec)
    if multi_specs:
        try:
            with bounded_statement(session, statement_timeout_ms):
                value_rows = session.execute(
                    text(
                        f"""
                        WITH {facet_scope},
                        value_counts AS (
                            SELECT property_name, value_text, count(*)::bigint AS value_count
                            FROM scoped
                            WHERE value_type NOT IN ('number', 'date')
                              AND value_text IS NOT NULL
                            GROUP BY property_name, value_text
                        ),
                        ranked AS (
                            SELECT
                                property_name,
                                value_text,
                                value_count,
                                row_number() OVER (
                                    PARTITION BY property_name
                                    ORDER BY value_count DESC, value_text
                                ) AS value_rank
                            FROM value_counts
                        )
                        SELECT property_name, value_text, value_count
                        FROM ranked
                        WHERE value_rank <= :max_facet_values
                        ORDER BY property_name, value_count DESC, value_text
                        """
                    ),
                    params,
                ).all()
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            facets.partial = True
            for spec in multi_specs.values():
                spec["pending"] = True
            return facets
        for key, value, count in value_rows:
            value_spec = multi_specs.get(str(key))
            if value_spec is None:
                continue
            value_spec["values"].append({"value": str(value), "count": int(count or 0)})
    return facets


__all__ = [
    "projected_neighbor_entity_ids",
    "projected_neighbor_type_counts",
    "projected_property_facets",
]
