"""Diagnostics for source-scoped unresolved relationship target entities."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    base_params,
    tenant_predicate_sql,
)


def scoped_unresolved_target_payloads(
    session: Session,
    project: Project,
    *,
    target_entity_type: str,
    namespaces: list[str],
    max_mappings: int,
    max_samples_per_mapping: int = 5,
) -> dict[str, Any]:
    """Return bounded diagnostics for unresolved targets missing hard IDs."""

    normalized_namespaces = sorted(
        {str(namespace).strip() for namespace in namespaces if str(namespace).strip()}
    )
    if not normalized_namespaces:
        return _empty_payload([])
    params = {
        **base_params(project),
        "entity_type": target_entity_type,
        "namespaces": normalized_namespaces,
    }
    max_mappings = max(0, int(max_mappings))
    mapping_rows = session.execute(
        text(
            f"""
            WITH scoped_targets AS (
                SELECT
                    e.id,
                    e.source_mapping_id,
                    e.source_identity_key,
                    m.datatable_id,
                    m.status,
                    m.schema_fingerprint,
                    m.mapping_config
                FROM entities e
                JOIN tabular_ontology_mappings m ON m.id = e.source_mapping_id
                WHERE e.project_id = :project_id
                  AND {tenant_predicate_sql("e")}
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
                  AND e.properties -> '_tabular' ->> 'unresolved_target' = 'true'
                  AND m.project_id = :project_id
                  AND {tenant_predicate_sql("m")}
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_identifier_claims c
                      WHERE c.project_id = :project_id
                        AND {tenant_predicate_sql("c")}
                        AND c.revoked_at IS NULL
                        AND c.entity_id = e.id
                        AND c.entity_type_name = :entity_type
                        AND c.namespace_name = ANY(:namespaces)
                  )
            ),
            grouped_targets AS (
                SELECT
                    source_mapping_id AS mapping_id,
                    datatable_id,
                    status,
                    schema_fingerprint,
                    mapping_config,
                    count(id)::bigint AS entity_count,
                    count(id) FILTER (
                        WHERE source_identity_key IS NOT NULL AND source_identity_key <> ''
                    )::bigint AS entities_with_source_identity_key
                FROM scoped_targets
                GROUP BY
                    source_mapping_id,
                    datatable_id,
                    status,
                    schema_fingerprint,
                    mapping_config
            ),
            summary AS (
                SELECT
                    coalesce(sum(entity_count), 0)::bigint AS total_entity_count,
                    count(*)::bigint AS mapping_count,
                    coalesce(sum(entities_with_source_identity_key), 0)::bigint
                        AS total_entities_with_source_identity_key
                FROM grouped_targets
            )
            SELECT
                grouped_targets.mapping_id,
                grouped_targets.datatable_id,
                grouped_targets.status,
                grouped_targets.schema_fingerprint,
                grouped_targets.mapping_config,
                grouped_targets.entity_count,
                grouped_targets.entities_with_source_identity_key,
                summary.total_entity_count,
                summary.mapping_count,
                summary.total_entities_with_source_identity_key
            FROM grouped_targets
            CROSS JOIN summary
            ORDER BY entity_count DESC, mapping_id ASC
            LIMIT :max_mappings
            """
        ),
        {**params, "max_mappings": max(max_mappings, 1)},
    ).all()
    if not mapping_rows:
        return _empty_payload(normalized_namespaces)
    total = int(mapping_rows[0].total_entity_count or 0)
    with_source_key = int(mapping_rows[0].total_entities_with_source_identity_key or 0)
    mapping_count = int(mapping_rows[0].mapping_count or 0)
    sampled_rows = mapping_rows[:max_mappings]
    mappings = [
        _mapping_payload(
            session,
            project=project,
            target_entity_type=target_entity_type,
            namespaces=normalized_namespaces,
            mapping_id=row.mapping_id,
            datatable_id=row.datatable_id,
            mapping_status=str(row.status or ""),
            schema_fingerprint=row.schema_fingerprint,
            mapping_config=dict(row.mapping_config or {}),
            entity_count=int(row.entity_count or 0),
            source_key_count=int(row.entities_with_source_identity_key or 0),
            max_samples=max_samples_per_mapping,
        )
        for row in sampled_rows
    ]
    return {
        "requested_namespaces": normalized_namespaces,
        "total_scoped_unresolved_target_entities": total,
        "mapping_count": mapping_count,
        "entities_with_source_identity_key": with_source_key,
        "entities_without_source_identity_key": max(total - with_source_key, 0),
        "mappings": mappings,
        "mapping_sample_size": len(mappings),
        "mappings_truncated": max(mapping_count - len(mappings), 0),
    }


def _mapping_payload(
    session: Session,
    *,
    project: Project,
    target_entity_type: str,
    namespaces: list[str],
    mapping_id: uuid.UUID,
    datatable_id: uuid.UUID,
    mapping_status: str,
    schema_fingerprint: str,
    mapping_config: dict[str, Any],
    entity_count: int,
    source_key_count: int,
    max_samples: int,
) -> dict[str, Any]:
    samples = session.execute(
        text(
            f"""
            SELECT e.id, e.canonical_name, e.source_identity_key, e.properties
            FROM entities e
            WHERE e.project_id = :project_id
              AND {tenant_predicate_sql("e")}
              AND e.entity_type = :entity_type
              AND e.archived_at IS NULL
              AND e.source_mapping_id = :mapping_id
              AND e.properties -> '_tabular' ->> 'unresolved_target' = 'true'
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_identifier_claims c
                  WHERE c.project_id = :project_id
                    AND {tenant_predicate_sql("c")}
                    AND c.revoked_at IS NULL
                    AND c.entity_id = e.id
                    AND c.entity_type_name = :entity_type
                    AND c.namespace_name = ANY(:namespaces)
              )
            ORDER BY e.canonical_name ASC, e.id ASC
            LIMIT :sample_size
            """
        ),
        {
            **base_params(project),
            "entity_type": target_entity_type,
            "mapping_id": mapping_id,
            "namespaces": namespaces,
            "sample_size": max(0, int(max_samples)),
        },
    ).all()
    return {
        "source_mapping_id": str(mapping_id),
        "source_datatable_id": str(datatable_id),
        "source_mapping_status": mapping_status,
        "schema_fingerprint": schema_fingerprint,
        "source_entity_type": str(mapping_config.get("entity_type") or ""),
        "scoped_unresolved_target_entities": entity_count,
        "entities_with_source_identity_key": source_key_count,
        "entities_without_source_identity_key": max(entity_count - source_key_count, 0),
        "relationship_policies": _relationship_policies(
            mapping_config,
            target_entity_type=target_entity_type,
        ),
        "samples": [_sample_payload(row) for row in samples],
    }


def _relationship_policies(
    mapping_config: dict[str, Any],
    *,
    target_entity_type: str,
) -> list[dict[str, Any]]:
    policies: list[dict[str, Any]] = []
    for relationship in mapping_config.get("relationship_mappings") or []:
        if not isinstance(relationship, dict):
            continue
        policy = relationship.get("unresolved_target_policy")
        if not isinstance(policy, dict):
            continue
        policy_entity_type = str(
            policy.get("entity_type") or relationship.get("target_entity_type") or ""
        )
        if policy_entity_type != target_entity_type:
            continue
        policies.append(
            {
                "relationship_type": relationship.get("relationship_type"),
                "target_entity_type": relationship.get("target_entity_type"),
                "source_columns": list(relationship.get("source_columns") or []),
                "target_identity_columns": list(relationship.get("target_identity_columns") or []),
                "policy_key": policy.get("key"),
                "mode": policy.get("mode"),
                "entity_type": policy_entity_type,
                "name_column": policy.get("name_column"),
                "identity_columns": list(policy.get("identity_columns") or []),
            }
        )
    return policies


def _sample_payload(row: Any) -> dict[str, Any]:
    properties = dict(row.properties or {})
    tabular = properties.get("_tabular") if isinstance(properties.get("_tabular"), dict) else {}
    identity = tabular.get("identity") if isinstance(tabular, dict) else {}
    if not isinstance(identity, dict):
        identity = {}
    relationship_type = tabular.get("relationship_type") if isinstance(tabular, dict) else None
    return {
        "entity_id": str(row.id),
        "canonical_name": row.canonical_name,
        "source_identity_key": row.source_identity_key,
        "relationship_type": relationship_type,
        "tabular_identity": dict(identity),
    }


def _empty_payload(namespaces: list[str]) -> dict[str, Any]:
    return {
        "requested_namespaces": namespaces,
        "total_scoped_unresolved_target_entities": 0,
        "mapping_count": 0,
        "entities_with_source_identity_key": 0,
        "entities_without_source_identity_key": 0,
        "mappings": [],
        "mapping_sample_size": 0,
        "mappings_truncated": 0,
    }
