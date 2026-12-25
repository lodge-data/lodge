"""Projection type-drift metrics for ontology audits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.auditing.accuracy_metrics import (
    _tenant_predicate_sql,
    base_params,
)


def source_projection_type_mismatches(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    sample_size: int,
) -> dict[str, Any]:
    """Return datatable entities whose type disagrees with active source mappings."""

    params = {
        **base_params(project),
        "entity_type": entity_type,
        "status": "active",
        "datatable_kind": "datatable",
        "entity_type_key": "entity_type",
        "sample_size": max(0, sample_size),
    }
    summary_rows = session.execute(
        text(
            f"""
            WITH active_mapping_types AS (
                SELECT
                    m.datatable_id,
                    array_agg(
                        DISTINCT jsonb_extract_path_text(m.mapping_config, :entity_type_key)
                    ) AS mapping_entity_types
                FROM tabular_ontology_mappings m
                WHERE m.project_id = :project_id
                  AND {_tenant_predicate_sql("m")}
                  AND m.status = :status
                GROUP BY m.datatable_id
            )
            SELECT
                e.source_asset_id,
                dt.display_name AS source_name,
                active_mapping_types.mapping_entity_types,
                count(*)::bigint AS entity_count
            FROM entities e
            JOIN active_mapping_types ON active_mapping_types.datatable_id = e.source_asset_id
            LEFT JOIN data_tables dt ON dt.id = e.source_asset_id
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind = :datatable_kind
              AND COALESCE(e.properties->'_tabular'->>'unresolved_target', 'false') != 'true'
              AND NOT (e.entity_type = ANY(active_mapping_types.mapping_entity_types))
            GROUP BY e.source_asset_id, dt.display_name, active_mapping_types.mapping_entity_types
            ORDER BY entity_count DESC, dt.display_name ASC
            """
        ),
        params,
    ).all()
    sample_rows = session.execute(
        text(
            f"""
            WITH active_mapping_types AS (
                SELECT
                    m.datatable_id,
                    array_agg(
                        DISTINCT jsonb_extract_path_text(m.mapping_config, :entity_type_key)
                    ) AS mapping_entity_types
                FROM tabular_ontology_mappings m
                WHERE m.project_id = :project_id
                  AND {_tenant_predicate_sql("m")}
                  AND m.status = :status
                GROUP BY m.datatable_id
            )
            SELECT
                e.id,
                e.canonical_name,
                e.source_asset_id,
                dt.display_name AS source_name,
                active_mapping_types.mapping_entity_types,
                e.source_locator
            FROM entities e
            JOIN active_mapping_types ON active_mapping_types.datatable_id = e.source_asset_id
            LEFT JOIN data_tables dt ON dt.id = e.source_asset_id
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind = :datatable_kind
              AND COALESCE(e.properties->'_tabular'->>'unresolved_target', 'false') != 'true'
              AND NOT (e.entity_type = ANY(active_mapping_types.mapping_entity_types))
            ORDER BY e.canonical_name ASC, e.id ASC
            LIMIT :sample_size
            """
        ),
        params,
    ).all()
    return {
        "count": sum(int(row.entity_count or 0) for row in summary_rows),
        "sources": [
            {
                "source_asset_id": str(row.source_asset_id),
                "source_name": row.source_name,
                "active_mapping_entity_types": list(row.mapping_entity_types or []),
                "entity_count": int(row.entity_count or 0),
            }
            for row in summary_rows
        ],
        "samples": [
            {
                "entity_id": str(row.id),
                "canonical_name": row.canonical_name,
                "source_asset_id": str(row.source_asset_id),
                "source_name": row.source_name,
                "active_mapping_entity_types": list(row.mapping_entity_types or []),
                "source_locator": row.source_locator,
            }
            for row in sample_rows
        ],
    }
