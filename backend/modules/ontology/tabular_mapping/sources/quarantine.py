"""Quarantine unreadable tabular ontology sources from active graph outputs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_namespace_ids_sql, same_scope_sql
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    semantic_fact_lift_projector_id,
    semantic_fact_lift_write_scope,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_mapping_id_for_relationship_scope,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine_entities import (
    archive_unsupported_entities,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine_sql import (
    inactive_mapping_candidate_counts_sql,
    tenant_sql,
    unsupported_inactive_entity_sql,
    unsupported_inactive_relationship_sql,
)


def quarantine_unreadable_mapping_outputs(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    actor_id: uuid.UUID | None,
) -> dict[str, int]:
    """Remove unsupported outputs from the active graph for one unreadable source."""

    timestamp = datetime.now(timezone.utc)
    relationship_contributions = 0
    relationship_edges = 0
    for projector_id, write_scope in _relationship_scopes_for_mapping(mapping):
        deleted = _delete_relationship_contribution_scope(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            projector_id=projector_id,
            write_scope=write_scope,
        )
        relationship_contributions += deleted["deleted_relationship_contributions"]
        relationship_edges += deleted["deleted_relationship_edges"]

    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "mapping_id": mapping.id,
        "datatable_id": datatable.id,
        "timestamp": timestamp,
        "actor_id": actor_id,
    }
    relationship_edges += _delete_unsupported_relationships(session, params)
    deleted_time_series_refs = _delete_time_series_refs(session, params)
    archived_entities = archive_unsupported_entities(session, params)
    revoked_claims = _revoke_source_identifier_claims(session, params)
    session.flush()
    return {
        "archived_entities": archived_entities,
        "deleted_relationship_edges": relationship_edges,
        "deleted_relationship_contributions": relationship_contributions,
        "revoked_identifier_claims": revoked_claims,
        "deleted_time_series_refs": deleted_time_series_refs,
    }


def _delete_relationship_contribution_scope(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projector_id: str,
    write_scope: str,
) -> dict[str, int]:
    mapping_id = tabular_mapping_id_for_relationship_scope(projector_id, write_scope)
    row = (
        session.execute(
            text(
                f"""
            WITH stale_contributions AS (
                SELECT contribution.id, contribution.relationship_id
                FROM ontology_relationship_contributions contribution
                WHERE contribution.project_id = :project_id
                  AND {tenant_sql("contribution")}
                  AND contribution.projector_id = :projector_id
                  AND contribution.write_scope = :write_scope
                  AND {
                    same_scope_sql(
                        "contribution.project_branch_id",
                        ":project_branch_id",
                        left_table="ontology_relationship_contributions",
                    )
                }
            ),
            stale_compact AS (
                SELECT assertion.branch_scope_id,
                       assertion.assertion_id,
                       assertion.relationship_id
                FROM tabular_relationship_assertions assertion
                JOIN entity_tabular_contributions source_row
                  ON source_row.id = assertion.entity_tabular_contribution_id
                WHERE :mapping_id IS NOT NULL
                  AND source_row.project_id = :project_id
                  AND {tenant_sql("source_row")}
                  AND source_row.mapping_id = :mapping_id
                  AND assertion.branch_scope_id = ANY({
                    owned_namespace_ids_sql(current_project_branch_id(), param="project_branch_id")
                })
            ),
            stale_relationships AS (
                SELECT relationship_id FROM stale_contributions
                UNION
                SELECT relationship_id FROM stale_compact
            ),
            stale_evidence AS MATERIALIZED (
                SELECT id
                FROM ontology_relationship_evidence evidence
                WHERE evidence.project_id = :project_id
                  AND {tenant_sql("evidence")}
                  AND {
                    same_scope_sql(
                        "evidence.project_branch_id",
                        ":project_branch_id",
                        left_table="ontology_relationship_evidence",
                    )
                }
                  AND evidence.projector_id = :projector_id
                  AND evidence.write_scope = :write_scope
            ),
            relationship_ids_to_delete AS (
                SELECT DISTINCT stale.relationship_id
                FROM stale_relationships stale
                WHERE stale.relationship_id IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1
                    FROM ontology_relationship_contributions other
                    WHERE other.project_id = :project_id
                      AND {tenant_sql("other")}
                      AND other.relationship_id = stale.relationship_id
                      AND other.status = 'active'
                      AND {
                    same_scope_sql(
                        "other.project_branch_id",
                        ":project_branch_id",
                        left_table="ontology_relationship_contributions",
                    )
                }
                      AND (
                        other.projector_id IS DISTINCT FROM :projector_id
                        OR other.write_scope IS DISTINCT FROM :write_scope
                      )
                  )
                  AND NOT EXISTS (
                    SELECT 1
                    FROM tabular_relationship_assertions other_assertion
                    JOIN entity_tabular_contributions other_row
                      ON other_row.id = other_assertion.entity_tabular_contribution_id
                    WHERE other_assertion.relationship_id = stale.relationship_id
                      AND other_row.project_id = :project_id
                      AND {tenant_sql("other_row")}
                      AND NOT EXISTS (
                        SELECT 1
                        FROM stale_compact doomed
                        WHERE doomed.branch_scope_id = other_assertion.branch_scope_id
                          AND doomed.assertion_id = other_assertion.assertion_id
                      )
                  )
            ),
            deleted_contributions AS (
                DELETE FROM ontology_relationship_contributions contribution
                USING stale_contributions stale
                WHERE contribution.id = stale.id
                RETURNING contribution.id
            ),
            deleted_compact AS (
                DELETE FROM tabular_relationship_assertions assertion
                USING stale_compact stale
                WHERE assertion.branch_scope_id = stale.branch_scope_id
                  AND assertion.assertion_id = stale.assertion_id
                RETURNING assertion.assertion_id
            ),
            deleted_relationships AS (
                DELETE FROM entity_relationships relationship
                USING relationship_ids_to_delete doomed
                WHERE relationship.id = doomed.relationship_id
                  AND relationship.project_id = :project_id
                  AND {tenant_sql("relationship")}
                  AND {
                    same_scope_sql(
                        "relationship.project_branch_id",
                        ":project_branch_id",
                        left_table="entity_relationships",
                    )
                }
                RETURNING relationship.id
            )
            SELECT
                (SELECT count(*)::bigint FROM stale_evidence)
                    AS deleted_relationship_contributions,
                (SELECT count(*)::bigint FROM deleted_relationships)
                    AS deleted_relationship_edges
            """
            ),
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "projector_id": projector_id,
                "write_scope": write_scope,
                "mapping_id": mapping_id,
                "project_branch_id": current_project_branch_id(),
            },
        )
        .mappings()
        .one()
    )
    return {
        "deleted_relationship_contributions": int(row["deleted_relationship_contributions"] or 0),
        "deleted_relationship_edges": int(row["deleted_relationship_edges"] or 0),
    }


def inactive_mapping_output_health(
    session: Session,
    *,
    project: Project,
    max_details: int,
) -> dict[str, Any]:
    """Find active graph rows still relying only on inactive tabular mappings."""

    params = {"project_id": project.id, "tenant_id": project.tenant_id, "limit": max_details}
    inactive_mapping_count = _inactive_mapping_count(session, project=project)
    if inactive_mapping_count == 0:
        return {
            "active_entities_from_inactive_mappings": 0,
            "active_relationships_from_inactive_mappings": 0,
            "detail_limit": max_details,
            "entity_samples": [],
            "relationship_samples": [],
        }
    candidates = _inactive_mapping_candidate_counts(session, project=project)
    if candidates["active_entity_candidates"] == 0 and candidates["relationship_candidates"] == 0:
        return {
            "active_entities_from_inactive_mappings": 0,
            "active_relationships_from_inactive_mappings": 0,
            "detail_limit": max_details,
            "entity_samples": [],
            "relationship_samples": [],
        }

    entity_count = session.execute(
        text(
            f"""
            SELECT count(*)::bigint AS row_count
            FROM ({unsupported_inactive_entity_sql()}) unsupported_entities
            """
        ),
        {
            **params,
            "active_revision_id": active_entity_graph_revision_id(session, project_id=project.id),
        },
    ).one()
    relationship_count = session.execute(
        text(
            f"""
            SELECT count(*)::bigint AS row_count
            FROM ({unsupported_inactive_relationship_sql()}) unsupported_relationships
            """
        ),
        params,
    ).one()
    return {
        "active_entities_from_inactive_mappings": int(entity_count.row_count or 0),
        "active_relationships_from_inactive_mappings": int(relationship_count.row_count or 0),
        "detail_limit": max_details,
        "entity_samples": _inactive_mapping_entity_samples(
            session,
            project=project,
            limit=max_details,
        ),
        "relationship_samples": _inactive_mapping_relationship_samples(
            session,
            project=project,
            limit=max_details,
        ),
    }


def _inactive_mapping_count(session: Session, *, project: Project) -> int:
    row = session.execute(
        text(
            f"""
            SELECT count(*)::bigint AS row_count
            FROM tabular_ontology_mappings mapping
            WHERE mapping.project_id = :project_id
              AND {tenant_sql("mapping")}
              AND mapping.status != 'active'
            """
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id},
    ).one()
    return int(row.row_count or 0)


def _inactive_mapping_candidate_counts(session: Session, *, project: Project) -> dict[str, int]:
    row = session.execute(
        text(inactive_mapping_candidate_counts_sql()),
        {"project_id": project.id, "tenant_id": project.tenant_id},
    ).one()
    return {
        "active_entity_candidates": int(row.active_entity_candidates or 0),
        "relationship_candidates": int(row.relationship_candidates or 0),
    }


def _delete_unsupported_relationships(
    session: Session,
    params: dict[str, Any],
) -> int:
    result = session.execute(
        text(
            f"""
            DELETE FROM entity_relationships r
            WHERE r.project_id = :project_id
              AND {tenant_sql("r")}
              AND EXISTS (
                SELECT 1
                FROM entity_tabular_contributions c
                WHERE c.project_id = :project_id
                  AND {tenant_sql("c")}
                  AND c.mapping_id = :mapping_id
                  AND c.relationship_id = r.id
              )
              AND NOT EXISTS (
                SELECT 1
                FROM ontology_relationship_contributions contribution
                WHERE contribution.relationship_id = r.id
                  AND contribution.project_id = :project_id
                  AND {tenant_sql("contribution")}
                  AND contribution.status = 'active'
              )
              AND NOT EXISTS (
                SELECT 1
                FROM entity_tabular_contributions other
                JOIN tabular_ontology_mappings other_mapping
                  ON other_mapping.id = other.mapping_id
                WHERE other.relationship_id = r.id
                  AND other.project_id = :project_id
                  AND {tenant_sql("other")}
                  AND other.mapping_id != :mapping_id
                  AND other_mapping.status = 'active'
              )
            """
        ),
        params,
    )
    return int(getattr(result, "rowcount", 0) or 0)


def _delete_time_series_refs(
    session: Session,
    params: dict[str, Any],
) -> int:
    result = session.execute(
        text(
            f"""
            DELETE FROM entity_timeseries_property_refs refs
            WHERE refs.project_id = :project_id
              AND {tenant_sql("refs")}
              AND refs.mapping_id = :mapping_id
            """
        ),
        params,
    )
    source_result = session.execute(
        text(
            f"""
            DELETE FROM entity_timeseries_source_refs refs
            WHERE refs.project_id = :project_id
              AND {tenant_sql("refs")}
              AND refs.mapping_id = :mapping_id
            """
        ),
        params,
    )
    session.execute(
        text(
            f"""
            DELETE FROM entity_timeseries_source_ref_coverage coverage
            WHERE coverage.project_id = :project_id
              AND {tenant_sql("coverage")}
              AND coverage.mapping_id = :mapping_id
            """
        ),
        params,
    )
    return int(getattr(result, "rowcount", 0) or 0) + int(
        getattr(source_result, "rowcount", 0) or 0
    )


def _revoke_source_identifier_claims(
    session: Session,
    params: dict[str, Any],
) -> int:
    result = session.execute(
        text(
            f"""
            UPDATE entity_identifier_claims claims
            SET revoked_at = :timestamp,
                revoked_by = :actor_id,
                updated_at = :timestamp,
                metadata_json = jsonb_set(
                    coalesce(claims.metadata_json, '{{}}'::jsonb),
                    '{{source_health}}',
                    jsonb_build_object(
                        'action',
                        'revoked_unreadable_source',
                        'mapping_id',
                        CAST(:mapping_id AS text),
                        'datatable_id',
                        CAST(:datatable_id AS text)
                    ),
                    true
                )
            WHERE claims.project_id = :project_id
              AND {tenant_sql("claims")}
              AND claims.revoked_at IS NULL
              AND claims.source_asset_kind = :datatable_asset_kind
              AND claims.source_asset_id = :datatable_id
              AND EXISTS (
                SELECT 1
                FROM entity_tabular_contributions c
                WHERE c.project_id = :project_id
                  AND {tenant_sql("c")}
                  AND c.mapping_id = :mapping_id
                  AND c.entity_id = claims.entity_id
              )
            """
        ),
        {**params, "datatable_asset_kind": AssetKind.DATATABLE.value},
    )
    return int(getattr(result, "rowcount", 0) or 0)


def _inactive_mapping_entity_samples(
    session: Session,
    *,
    project: Project,
    limit: int,
) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in session.execute(
            text(
                f"""
                SELECT
                    unsupported.entity_id::text AS entity_id,
                    e.entity_type,
                    e.canonical_name,
                    unsupported.mapping_id::text AS mapping_id
                FROM ({unsupported_inactive_entity_sql()}) unsupported
                JOIN entities e ON e.id = unsupported.entity_id
                ORDER BY e.updated_at DESC NULLS LAST, e.id ASC
                LIMIT :limit
                """
            ),
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "limit": limit,
                "active_revision_id": active_entity_graph_revision_id(
                    session, project_id=project.id
                ),
            },
        )
        .mappings()
        .all()
    ]


def _inactive_mapping_relationship_samples(
    session: Session,
    *,
    project: Project,
    limit: int,
) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in session.execute(
            text(
                f"""
                SELECT
                    unsupported.relationship_id::text AS relationship_id,
                    r.relationship_type,
                    unsupported.mapping_id::text AS mapping_id
                FROM ({unsupported_inactive_relationship_sql()}) unsupported
                JOIN entity_relationships r ON r.id = unsupported.relationship_id
                ORDER BY r.updated_at DESC NULLS LAST, r.id ASC
                LIMIT :limit
                """
            ),
            {"project_id": project.id, "tenant_id": project.tenant_id, "limit": limit},
        )
        .mappings()
        .all()
    ]


def _relationship_scopes_for_mapping(mapping: TabularOntologyMapping) -> list[tuple[str, str]]:
    scopes = [
        (
            tabular_relationship_projector_id(mapping.id),
            tabular_relationship_write_scope(mapping.id),
        )
    ]
    for lift in (mapping.mapping_config or {}).get("semantic_fact_lifts") or []:
        if not isinstance(lift, dict):
            continue
        key = str(lift.get("key") or "").strip()
        if key:
            scopes.append(
                (
                    semantic_fact_lift_projector_id(mapping.id, key),
                    semantic_fact_lift_write_scope(mapping.id, key),
                )
            )
    return scopes


__all__ = [
    "inactive_mapping_output_health",
    "quarantine_unreadable_mapping_outputs",
]
