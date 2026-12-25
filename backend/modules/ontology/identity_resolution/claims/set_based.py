"""Narrow set-based identifier-claim backfill for flat contract properties."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.claims.extraction import (
    default_allowed_namespaces_for_entity_type,
)
from backend.modules.ontology.identity_resolution.claims.mapping_certification import (
    mapping_certification_ctes,
)
from backend.modules.ontology.identity_resolution.claims.warm_coverage import (
    claim_coverage_generation,
    has_exact_warm_claim_coverage,
    store_exact_warm_claim_coverage,
)
from backend.modules.ontology.identity_resolution.types_identifiers import (
    CUSTOM_NORMALIZED_NAMESPACES,
)

logger = logging.getLogger(__name__)


def _log_legacy_fallback(reason: str, *, project_id: uuid.UUID) -> None:
    logger.info(
        "Identifier claim backfill path=legacy_fallback reason=%s project=%s",
        reason,
        project_id,
    )


def try_backfill_flat_configured_property_claims(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
    configured_namespaces: frozenset[str],
    namespaces: Mapping[str, IdentityNamespace],
) -> tuple[int, int] | None:
    """Insert flat generic configured claims in SQL, or return ``None`` to fall back."""

    if (
        session.get_bind().dialect.name != "postgresql"
        or entity_type_name is None
        or len(configured_namespaces) != 1
        or default_allowed_namespaces_for_entity_type(entity_type_name)
    ):
        _log_legacy_fallback("unsupported_contract_shape", project_id=project_id)
        return None
    namespace_name = next(iter(configured_namespaces))
    namespace = namespaces.get(namespace_name)
    if namespace is None or namespace_name in CUSTOM_NORMALIZED_NAMESPACES:
        _log_legacy_fallback("unsupported_namespace", project_id=project_id)
        return None

    params = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "entity_type_name": entity_type_name,
        "namespace_id": namespace.id,
        "namespace_name": namespace_name,
        "inserted_at": utcnow(),
        **branch_scope_sql_params(),
    }
    entity_scope = branch_resource_overlay_predicate_sql(
        "entity",
        resource_kind=AssetKind.ENTITY.value,
    )
    contribution_scope = branch_overlay_predicate_sql(
        "contribution", table="ontology_entity_contributions"
    )
    claim_scope = branch_overlay_predicate_sql("existing", table="entity_identifier_claims")
    mapping_scope = branch_overlay_predicate_sql("mapping", table="tabular_ontology_mappings")

    if has_exact_warm_claim_coverage(
        session,
        params=params,
        contribution_scope=contribution_scope,
        mapping_scope=mapping_scope,
    ):
        logger.info("Identifier claim backfill path=set_based_warm project=%s", project_id)
        return 0, 0
    coverage_generation = claim_coverage_generation(session, params=params)

    # Tabular materialization persists identity columns at the governed
    # ``_tabular.identity`` path. Mapping metadata proves the exact property
    # path without walking every key in every entity's property bag.
    mapping_ctes = mapping_certification_ctes(mapping_scope)
    candidate_sql = f"""
            WITH {mapping_ctes}, existing_claims AS MATERIALIZED (
              SELECT existing.entity_id, existing.normalized_value
              FROM entity_identifier_claims existing
              WHERE existing.project_id = :project_id
                AND existing.entity_type_name = :entity_type_name
                AND existing.namespace_name = :namespace_name
                AND existing.revoked_at IS NULL
                AND (
                  (:tenant_id IS NULL AND existing.tenant_id IS NULL)
                  OR existing.tenant_id = :tenant_id
                )
                AND {claim_scope}
            ), eligibility AS MATERIALIZED (
              SELECT NOT EXISTS (
                SELECT 1
                FROM entities entity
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
                           ->certified.nested_identity_column
                    ELSE entity.properties::jsonb->certified.claim_property
                  END AS raw_json,
                  CASE
                    WHEN certified.nested_identity_column IS NOT NULL
                    THEN entity.properties::jsonb->'_tabular'->'identity'
                           ->>certified.nested_identity_column
                    ELSE entity.properties::jsonb->>certified.claim_property
                  END AS raw_value
                ) extracted ON TRUE
                WHERE entity.project_id = :project_id
                  AND entity.entity_type = :entity_type_name
                  AND entity.archived_at IS NULL
                  AND (
                    (:tenant_id IS NULL AND entity.tenant_id IS NULL)
                    OR entity.tenant_id = :tenant_id
                  )
                  AND {entity_scope}
                  AND NOT (
                    (
                    certified.id IS NOT NULL
                    AND entity.source_identity_key IS NOT NULL
                    AND entity.properties::jsonb->'_tabular'->>'mapping_id'
                          IS NOT DISTINCT FROM certified.id::text
                    AND entity.mention_count = 1
                    AND cardinality(entity.source_documents) = 0
                    AND entity.projection_run_id IS NOT NULL
                    AND provenance_projection.id IS NOT NULL
                    AND provenance_projection.completed_at IS NOT NULL
                    AND entity.updated_at <= provenance_projection.completed_at
                    AND provenance_projection.metadata_json->>'mapping_id'
                          IS NOT DISTINCT FROM certified.id::text
                    AND provenance_projection.metadata_json->>'schema_fingerprint'
                          IS NOT DISTINCT FROM certified.schema_fingerprint
                    AND (
                      (
                        certified.claim_property IS NULL
                        AND certified.nested_identity_column IS NULL
                      )
                      OR extracted.raw_json IS NULL
                      OR (
                        (
                          jsonb_typeof(extracted.raw_json) = 'number'
                          AND extracted.raw_value ~ '^-?(0|[1-9][0-9]*)$'
                        )
                        OR (
                          jsonb_typeof(extracted.raw_json) = 'string'
                          AND extracted.raw_value ~ '^[ -~]+$'
                        )
                      )
                    )
                    )
                  )
              ) AND NOT EXISTS (
                SELECT 1
                FROM ontology_entity_contributions contribution
                WHERE contribution.project_id = :project_id
                  AND contribution.entity_type = :entity_type_name
                  AND contribution.source_asset_kind NOT IN ('human_edit', 'operation')
                  AND (
                    (:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                    OR contribution.tenant_id = :tenant_id
                  )
                  AND {contribution_scope}
              ) AS eligible
            )
            """
    inserted_result = session.execute(
        text(
            f"""
            {candidate_sql}
              INSERT INTO entity_identifier_claims (
                id, created_at, updated_at, tenant_id, project_id,
                project_branch_id, entity_id, entity_type_name, namespace_id,
                namespace_name, raw_value, normalized_value, source_asset_kind,
                source_asset_id, source_locator, source_materialization_id,
                projection_run_id, ontology_entity_contribution_id, confidence,
                validation_status, metadata_json
              )
              SELECT
                gen_random_uuid(), :inserted_at, :inserted_at,
                entity.tenant_id, entity.project_id, :project_branch_id,
                entity.id, entity.entity_type, :namespace_id,
                :namespace_name, extracted.raw_value,
                regexp_replace(
                  translate(
                    btrim(extracted.raw_value),
                    'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
                    'abcdefghijklmnopqrstuvwxyz'
                  ),
                  ' +', ' ', 'g'
                ),
                entity.source_asset_kind, entity.source_asset_id,
                entity.source_locator, entity.source_materialization_id,
                CASE
                  WHEN {
                same_scope_sql(
                    "provenance_projection.project_branch_id",
                    ":project_branch_id",
                    left_table="ontology_projection_runs",
                )
            }
                  THEN entity.projection_run_id
                  ELSE NULL
                END,
                NULL, 1.0, 'valid',
                jsonb_strip_nulls(
                  jsonb_build_object(
                    'source_path', CASE
                      WHEN certified.nested_identity_column IS NOT NULL
                      THEN '_tabular.identity.' || certified.nested_identity_column
                      ELSE certified.claim_property
                    END,
                    'source', 'entity.properties.contract_identity',
                    'orphaned_projection_run_id',
                    CASE
                      WHEN entity.projection_run_id IS NOT NULL
                        AND NOT ({
                same_scope_sql(
                    "provenance_projection.project_branch_id",
                    ":project_branch_id",
                    left_table="ontology_projection_runs",
                )
            })
                      THEN entity.projection_run_id::text
                      ELSE NULL
                    END
                  )
                )
              FROM entities entity
              JOIN certified_mappings certified
                ON certified.id = entity.source_mapping_id
               AND (
                 certified.claim_property IS NOT NULL
                 OR certified.nested_identity_column IS NOT NULL
               )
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
              LEFT JOIN existing_claims existing
               ON existing.entity_id = entity.id
               AND existing.normalized_value = regexp_replace(
                 translate(
                   btrim(extracted.raw_value),
                   'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
                   'abcdefghijklmnopqrstuvwxyz'
                 ),
                 ' +', ' ', 'g'
               )
              CROSS JOIN eligibility
              WHERE eligibility.eligible
                AND entity.project_id = :project_id
                AND entity.entity_type = :entity_type_name
                AND entity.archived_at IS NULL
                AND (
                  (:tenant_id IS NULL AND entity.tenant_id IS NULL)
                  OR entity.tenant_id = :tenant_id
                )
                AND {entity_scope}
                AND extracted.raw_value IS NOT NULL
                AND btrim(extracted.raw_value) <> ''
                AND existing.entity_id IS NULL
            """
        ),
        params,
    )
    reported_rowcount = getattr(inserted_result, "rowcount", None)
    if not isinstance(reported_rowcount, int) or reported_rowcount < 0:
        raise RuntimeError("PostgreSQL did not report the identifier claim insert count")
    inserted = reported_rowcount
    if inserted == 0:
        # A warm no-op needs to remain on the fast path. Recheck only the narrow
        # certificate: the overlay advisory locks exclude the sole writer that
        # can establish valid tabular provenance between these statements, while
        # ordinary entity mutations advance updated_at past the certified
        # projection completion and can therefore only make this check fail closed.
        eligible = session.execute(
            text(
                f"""
                {candidate_sql}
                SELECT eligible FROM eligibility
                """
            ),
            params,
        ).scalar_one()
        if not bool(eligible):
            _log_legacy_fallback("uncertified_entity_shape", project_id=project_id)
            return None
        return 0, 0
    coverage_counts = session.execute(
        text(
            f"""
            SELECT
              (
                SELECT count(*)::bigint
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
              ) AS claim_count,
              (
                SELECT count(*)::bigint
                FROM entities entity
                WHERE entity.project_id = :project_id
                  AND entity.entity_type = :entity_type_name
                  AND entity.archived_at IS NULL
                  AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL)
                       OR entity.tenant_id = :tenant_id)
                  AND {entity_scope}
              ) AS entity_count
            """
        ),
        params,
    ).one()
    current_generation = claim_coverage_generation(session, params=params)
    if (
        current_generation == coverage_generation + 1
        and int(coverage_counts.claim_count) == inserted
        and int(coverage_counts.entity_count) == inserted
    ):
        stored = store_exact_warm_claim_coverage(
            session,
            params=params,
            coverage_generation=current_generation,
            claim_count=inserted,
            entity_count=inserted,
        )
        logger.info(
            "Identifier claim cold coverage certificate=%s claims=%d project=%s",
            "stored" if stored else "raced",
            inserted,
            project_id,
        )
    orphaned_projection_run_count = session.execute(
        text(
            f"""
            SELECT count(DISTINCT metadata_json->>'orphaned_projection_run_id')
            FROM entity_identifier_claims claim
            WHERE claim.project_id = :project_id
              AND claim.entity_type_name = :entity_type_name
              AND claim.namespace_name = :namespace_name
              AND {
                same_scope_sql(
                    "claim.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_identifier_claims",
                )
            }
              AND claim.created_at = :inserted_at
              AND claim.metadata_json ? 'orphaned_projection_run_id'
              AND (
                (:tenant_id IS NULL AND claim.tenant_id IS NULL)
                OR claim.tenant_id = :tenant_id
              )
            """
        ),
        params,
    ).scalar_one()
    return inserted, int(orphaned_projection_run_count or 0)


__all__ = [
    "try_backfill_flat_configured_property_claims",
]
