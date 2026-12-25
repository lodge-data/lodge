"""Indexed exact-claim coverage certification for warm backfills."""

import logging
from collections.abc import Mapping
from time import perf_counter
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)
from backend.modules.ontology.identity_resolution.claims.mapping_certification import (
    mapping_certification_ctes,
)

logger = logging.getLogger(__name__)

_CURRENT_GENERATION_SQL = """
SELECT COALESCE((
  SELECT MAX(generation)
  FROM entity_resolution_claim_coverage_generations
  WHERE project_id = :project_id
), 0)::bigint
"""
# Generations are append-only (one row per bump per statement). Only the
# maximum matters, so whoever reads it prunes the rows below it. SKIP LOCKED
# keeps two pruners, or a pruner and an in-flight bump, from ever waiting on
# each other: the point of this table's shape is that nothing here blocks.
_PRUNE_GENERATIONS_SQL = """
DELETE FROM entity_resolution_claim_coverage_generations
WHERE ctid IN (
  SELECT ctid FROM entity_resolution_claim_coverage_generations
  WHERE project_id = :project_id
    AND generation < :coverage_generation
  FOR UPDATE SKIP LOCKED
)
"""

_CACHED_COVERAGE_SQL = f"""
SELECT claim_count, entity_count
FROM entity_resolution_claim_coverage_certificates
WHERE project_id = :project_id
  AND {
    same_scope_sql(
        "project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_claim_coverage_certificates",
    )
}
  AND tenant_id IS NOT DISTINCT FROM :tenant_id
  AND entity_type_name = :entity_type_name
  AND namespace_id = :namespace_id
  AND namespace_name = :namespace_name
  AND generation = :coverage_generation
"""

_STORE_COVERAGE_SQL = """
INSERT INTO entity_resolution_claim_coverage_certificates (
  id, project_id, project_branch_id, tenant_id, entity_type_name,
  namespace_id, namespace_name, generation, claim_count, entity_count,
  certified_at
)
SELECT
  gen_random_uuid(), :project_id, :project_branch_id, :tenant_id, :entity_type_name,
  :namespace_id, :namespace_name, :coverage_generation, :claim_count,
  :entity_count, now()
WHERE :coverage_generation = COALESCE((
  SELECT MAX(generation)
  FROM entity_resolution_claim_coverage_generations
  WHERE project_id = :project_id
), 0)
ON CONFLICT ON CONSTRAINT uq_resolution_claim_coverage_certificate
DO UPDATE SET
  generation = EXCLUDED.generation,
  claim_count = EXCLUDED.claim_count,
  entity_count = EXCLUDED.entity_count,
  certified_at = EXCLUDED.certified_at
"""

WARM_CLAIM_CERTIFICATE_SQL = """
entity.exact_shape
AND warm_claim.id IS NOT NULL
AND warm_claim.namespace_id = :namespace_id
AND warm_claim.raw_value IS NOT DISTINCT FROM entity.raw_value
AND warm_claim.normalized_value IS NOT DISTINCT FROM regexp_replace(
  translate(
    btrim(entity.raw_value),
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
    'abcdefghijklmnopqrstuvwxyz'
  ),
  ' +', ' ', 'g'
)
AND warm_claim.created_at >= entity.updated_at
AND warm_claim.source_asset_kind IS NOT DISTINCT FROM entity.source_asset_kind
AND warm_claim.source_asset_id IS NOT DISTINCT FROM entity.source_asset_id
AND COALESCE(warm_claim.source_locator, 'null'::jsonb)
      = COALESCE(entity.source_locator, 'null'::jsonb)
AND warm_claim.source_materialization_id
      IS NOT DISTINCT FROM entity.source_materialization_id
AND warm_claim.validation_status = 'valid'
AND warm_claim.confidence = 1.0
AND warm_claim.metadata_json->>'source_path'
      = entity.source_path
AND warm_claim.metadata_json->>'source'
      = 'entity.properties.contract_identity'
AND (
  (
    entity.projection_branch_id IS NOT DISTINCT FROM :project_branch_id
    AND warm_claim.projection_run_id IS NOT DISTINCT FROM entity.projection_run_id
    AND NOT (warm_claim.metadata_json ? 'orphaned_projection_run_id')
  )
  OR (
    entity.projection_branch_id IS DISTINCT FROM :project_branch_id
    AND warm_claim.projection_run_id IS NULL
    AND warm_claim.metadata_json->>'orphaned_projection_run_id'
          = entity.projection_run_id::text
  )
)
"""


def has_exact_warm_claim_coverage(
    session: Session,
    *,
    params: Mapping[str, Any],
    contribution_scope: str,
    mapping_scope: str,
) -> bool:
    """Return whether every visible entity has one exact, current claim."""

    mapping_ctes = mapping_certification_ctes(mapping_scope)
    logger.info(
        "Identifier claim warm coverage state=start project=%s",
        params["project_id"],
    )
    started = perf_counter()
    generation = _current_generation(session, params=params)
    cached = session.execute(
        text(_CACHED_COVERAGE_SQL),
        {**dict(params), "coverage_generation": generation},
    ).first()
    if cached is not None:
        logger.info(
            "Identifier claim warm coverage result=covered reason=certificate "
            "elapsed_sec=%.3f claims=%d entities=%d project=%s",
            perf_counter() - started,
            cached.claim_count,
            cached.entity_count,
            params["project_id"],
        )
        return True
    has_candidate_claim = session.execute(
        text(
            f"""
            SELECT EXISTS (
              SELECT 1
              FROM entity_identifier_claims claim
              WHERE claim.project_id = :project_id
                AND {
                same_scope_sql(
                    "claim.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_identifier_claims",
                )
            }
                AND claim.entity_type_name = :entity_type_name
                AND claim.namespace_id = :namespace_id
                AND claim.namespace_name = :namespace_name
                AND claim.revoked_at IS NULL
                AND claim.entity_id IS NOT NULL
                AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                     OR claim.tenant_id = :tenant_id)
              LIMIT 1
            )
            """
        ),
        dict(params),
    ).scalar_one()
    if not bool(has_candidate_claim):
        logger.info(
            "Identifier claim warm coverage result=miss reason=no_claim "
            "elapsed_sec=%.3f project=%s",
            perf_counter() - started,
            params["project_id"],
        )
        return False
    result = session.execute(
        text(
            f"""
            WITH {mapping_ctes}
            , entity_shadows AS MATERIALIZED (
              SELECT branch_change.logical_resource_id
              FROM project_branch_changes branch_change
              WHERE :current_project_branch_id IS NOT NULL
                AND branch_change.branch_id = :current_project_branch_id
                AND branch_change.resource_kind = 'entity'
              GROUP BY branch_change.logical_resource_id
            )
            , visible_entity_certificates AS MATERIALIZED (
              SELECT
                entity.id,
                entity.updated_at,
                entity.source_asset_kind,
                entity.source_asset_id,
                entity.source_locator,
                entity.source_materialization_id,
                entity.projection_run_id,
                provenance_projection.project_branch_id AS projection_branch_id,
                extracted.raw_value,
                CASE
                  WHEN certified.nested_identity_column IS NOT NULL
                  THEN '_tabular.identity.' || certified.nested_identity_column
                  ELSE certified.claim_property
                END AS source_path,
                (
                  certified.id IS NOT NULL
                  AND entity.source_identity_key IS NOT NULL
                  AND entity.properties::jsonb->'_tabular'->>'mapping_id'
                        IS NOT DISTINCT FROM certified.id::text
                  AND entity.mention_count = 1
                  AND cardinality(entity.source_documents) = 0
                  AND provenance_projection.id IS NOT NULL
                ) AS exact_shape
              FROM entities entity
              LEFT JOIN entity_shadows shadow
                ON shadow.logical_resource_id = entity.id
              LEFT JOIN certified_mappings certified
                ON certified.id = entity.source_mapping_id
              LEFT JOIN ontology_projection_runs provenance_projection
                ON provenance_projection.id = entity.projection_run_id
               AND provenance_projection.project_id = :project_id
               AND {
                same_scope_sql(
                    "provenance_projection.project_branch_id",
                    "entity.project_branch_id",
                    left_table="ontology_projection_runs",
                    right_table="entities",
                )
            }
              LEFT JOIN LATERAL (
                SELECT CASE
                  WHEN certified.nested_identity_column IS NOT NULL
                  THEN entity.properties::jsonb->'_tabular'->'identity'
                         ->>certified.nested_identity_column
                  ELSE entity.properties::jsonb->>certified.claim_property
                END AS raw_value
              ) extracted ON TRUE
              WHERE entity.project_id = :project_id
                AND entity.entity_type = :entity_type_name
                AND entity.archived_at IS NULL
                AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL)
                     OR entity.tenant_id = :tenant_id)
                AND (
                  (
                    :current_project_branch_id IS NULL
                    AND {main_owned_sql("entity", table="entities")}
                  )
                  OR (
                    :current_project_branch_id IS NOT NULL
                    AND (
                      {
                branch_owned_sql("entity", param="current_project_branch_id", table="entities")
            }
                      OR (
                        {main_owned_sql("entity", table="entities")}
                        AND shadow.logical_resource_id IS NULL
                      )
                    )
                  )
                )
            ), claim_coverage AS (
              SELECT
                count(warm_claim.id)::bigint AS claim_count,
                COALESCE(bool_and(({WARM_CLAIM_CERTIFICATE_SQL})), TRUE) AS exact
              FROM visible_entity_certificates entity
              LEFT JOIN entity_identifier_claims warm_claim
                ON warm_claim.entity_id = entity.id
               AND warm_claim.project_id = :project_id
               AND {
                same_scope_sql(
                    "warm_claim.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_identifier_claims",
                )
            }
               AND warm_claim.entity_type_name = :entity_type_name
               AND warm_claim.namespace_name = :namespace_name
               AND warm_claim.revoked_at IS NULL
               AND ((:tenant_id IS NULL AND warm_claim.tenant_id IS NULL)
                    OR warm_claim.tenant_id = :tenant_id)
            )
            SELECT coverage.exact AS exact_claims,
               coverage.claim_count,
               (SELECT count(*)::bigint FROM visible_entity_certificates)
                 AS entity_count,
               NOT EXISTS (
                 SELECT 1
                 FROM entity_identifier_claims duplicate_claim
                 WHERE duplicate_claim.project_id = :project_id
                   AND {
                same_scope_sql(
                    "duplicate_claim.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_identifier_claims",
                )
            }
                   AND duplicate_claim.entity_type_name = :entity_type_name
                   AND duplicate_claim.namespace_name = :namespace_name
                   AND duplicate_claim.revoked_at IS NULL
                   AND duplicate_claim.entity_id IS NOT NULL
                   AND ((:tenant_id IS NULL AND duplicate_claim.tenant_id IS NULL)
                        OR duplicate_claim.tenant_id = :tenant_id)
                 GROUP BY duplicate_claim.entity_id
                 HAVING count(*) <> 1
               ) AS unique_claims,
               NOT EXISTS (
              SELECT 1
              FROM ontology_entity_contributions contribution
              WHERE contribution.project_id = :project_id
                AND contribution.entity_type = :entity_type_name
                AND contribution.source_asset_kind NOT IN ('human_edit', 'operation')
                AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                     OR contribution.tenant_id = :tenant_id)
                AND {contribution_scope}
            ) AS no_contributions
            FROM claim_coverage coverage
            """
        ),
        dict(params),
    ).one()
    covered = bool(
        result.exact_claims
        and result.claim_count == result.entity_count
        and result.unique_claims
        and result.no_contributions
    )
    reason = _coverage_reason(
        exact_claims=bool(result.exact_claims),
        claim_count=int(result.claim_count),
        entity_count=int(result.entity_count),
        unique_claims=bool(result.unique_claims),
        no_contributions=bool(result.no_contributions),
    )
    logger.info(
        "Identifier claim warm coverage result=%s reason=%s elapsed_sec=%.3f "
        "claims=%d entities=%d project=%s",
        "covered" if covered else "miss",
        reason,
        perf_counter() - started,
        result.claim_count,
        result.entity_count,
        params["project_id"],
    )
    if covered and _current_generation(session, params=params) == generation:
        store_exact_warm_claim_coverage(
            session,
            params=params,
            coverage_generation=generation,
            claim_count=int(result.claim_count),
            entity_count=int(result.entity_count),
        )
    return covered


def _current_generation(session: Session, *, params: Mapping[str, Any]) -> int:
    return int(session.execute(text(_CURRENT_GENERATION_SQL), dict(params)).scalar_one())


def claim_coverage_generation(session: Session, *, params: Mapping[str, Any]) -> int:
    """Return the project input generation used to fence a certificate write.

    Rows below the value read are pruned here, so a project's generation
    table stays bounded whether or not a certificate is ever stored.
    """

    generation = _current_generation(session, params=params)
    if generation:
        session.execute(
            text(_PRUNE_GENERATIONS_SQL),
            {"project_id": params["project_id"], "coverage_generation": generation},
        )
    return generation


def store_exact_warm_claim_coverage(
    session: Session,
    *,
    params: Mapping[str, Any],
    coverage_generation: int,
    claim_count: int,
    entity_count: int,
) -> bool:
    """Store exact coverage only if no tracked input changed since proof."""

    result = session.execute(
        text(_STORE_COVERAGE_SQL),
        {
            **dict(params),
            "coverage_generation": coverage_generation,
            "claim_count": claim_count,
            "entity_count": entity_count,
        },
    )
    return getattr(result, "rowcount", None) == 1


def _coverage_reason(
    *,
    exact_claims: bool,
    claim_count: int,
    entity_count: int,
    unique_claims: bool,
    no_contributions: bool,
) -> str:
    if not unique_claims:
        return "duplicate_claim"
    if claim_count != entity_count:
        return "claim_count_mismatch"
    if not exact_claims:
        return "inexact_claim"
    if not no_contributions:
        return "contribution_claim"
    return "covered"


__all__ = [
    "claim_coverage_generation",
    "has_exact_warm_claim_coverage",
    "store_exact_warm_claim_coverage",
]
