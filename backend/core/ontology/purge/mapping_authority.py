"""Primary source-pointer handoff for mapping purge survivors."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session


def handoff_surviving_entity_authority(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    mapping_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
) -> None:
    """Replace a retired primary source pointer with surviving authority."""

    if not entity_ids:
        return
    params = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "mapping_id": mapping_id,
        "entity_ids": entity_ids,
    }
    session.execute(
        text(
            """
            WITH replacement AS (
                SELECT DISTINCT ON (c.entity_id)
                    c.entity_id,
                    c.mapping_id,
                    c.datatable_id,
                    c.row_key
                FROM entity_tabular_contributions c
                JOIN tabular_ontology_mappings m ON m.id = c.mapping_id
                WHERE c.entity_id = ANY(CAST(:entity_ids AS uuid[]))
                  AND c.mapping_id <> :mapping_id
                  AND m.status = 'active'
                ORDER BY c.entity_id, c.updated_at DESC, c.id DESC
            )
            UPDATE entities e
            SET source_mapping_id = replacement.mapping_id,
                source_asset_kind = 'datatable',
                source_asset_id = replacement.datatable_id,
                source_identity_key = replacement.row_key,
                properties = coalesce(e.properties::jsonb, '{}'::jsonb)
                    || jsonb_build_object(
                        '_tabular',
                        coalesce((e.properties::jsonb)->'_tabular', '{}'::jsonb)
                        || jsonb_build_object(
                            'mapping_id', replacement.mapping_id::text,
                            'row_key', replacement.row_key
                        )
                    )
            FROM replacement
            WHERE e.id = replacement.entity_id
              AND e.project_id = :project_id
              AND e.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND e.source_mapping_id = :mapping_id
            """
        ),
        params,
    )
    # Document-supported survivors may have no replacement tabular mapping.
    # Their old tabular identity is no longer authoritative, so clear it.
    session.execute(
        text(
            """
            UPDATE entities e
            SET source_mapping_id = NULL,
                source_identity_key = NULL,
                properties = coalesce(e.properties::jsonb, '{}'::jsonb) - '_tabular'
            WHERE e.id = ANY(CAST(:entity_ids AS uuid[]))
              AND e.project_id = :project_id
              AND e.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND e.source_mapping_id = :mapping_id
            """
        ),
        params,
    )


def handoff_surviving_relationship_authority(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    relationship_projector: str,
    semantic_prefix: str,
    relationship_ids: list[uuid.UUID],
) -> None:
    """Replace retired relationship projector pointers on shared edges."""

    if not relationship_ids:
        return
    params = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "relationship_projector": relationship_projector,
        "semantic_pattern": f"{semantic_prefix}%",
        "relationship_ids": relationship_ids,
    }
    session.execute(
        text(
            """
            WITH replacement AS (
                SELECT DISTINCT ON (c.relationship_id)
                    c.relationship_id,
                    c.projector_id,
                    c.write_scope,
                    c.source_asset_kind,
                    c.source_asset_id,
                    c.source_materialization_id,
                    c.source_locator,
                    c.output_locator
                FROM ontology_relationship_evidence c
                WHERE c.relationship_id = ANY(CAST(:relationship_ids AS uuid[]))
                  AND c.status = 'active'
                  AND (
                    c.projector_id IS NULL
                    OR (
                        c.projector_id <> :relationship_projector
                        AND c.projector_id NOT LIKE :semantic_pattern
                    )
                  )
                ORDER BY c.relationship_id, c.updated_at DESC, c.id DESC
            )
            UPDATE entity_relationships r
            SET projector_id = replacement.projector_id,
                write_scope = replacement.write_scope,
                source_asset_kind = replacement.source_asset_kind,
                source_asset_id = replacement.source_asset_id,
                source_materialization_id = replacement.source_materialization_id,
                source_locator = replacement.source_locator,
                output_locator = replacement.output_locator
            FROM replacement
            WHERE r.id = replacement.relationship_id
              AND r.project_id = :project_id
              AND r.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND (
                r.projector_id = :relationship_projector
                OR r.projector_id LIKE :semantic_pattern
              )
            """
        ),
        params,
    )
    session.execute(
        text(
            """
            UPDATE entity_relationships r
            SET projector_id = NULL,
                write_scope = NULL,
                source_asset_kind = NULL,
                source_asset_id = NULL,
                source_materialization_id = NULL,
                source_locator = NULL,
                output_locator = NULL
            WHERE r.id = ANY(CAST(:relationship_ids AS uuid[]))
              AND r.project_id = :project_id
              AND r.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND (
                r.projector_id = :relationship_projector
                OR r.projector_id LIKE :semantic_pattern
              )
            """
        ),
        params,
    )


__all__ = [
    "handoff_surviving_entity_authority",
    "handoff_surviving_relationship_authority",
]
