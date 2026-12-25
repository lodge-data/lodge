"""PostgreSQL statements for the external hard-identifier candidate spool."""

from backend.core.ontology.branch_scope import branch_resource_overlay_predicate_sql
from backend.modules.ontology.identity_resolution.hard_ids.single_hard_id import (
    _SINGLE_HARD_IDENTIFIER_CANDIDATES_SQL,
)

SPOOL_TABLE = "tmp_single_hard_identifier_candidates"
EXCLUSION_TABLE = "tmp_single_hard_identifier_exclusions"
ENDPOINT_TABLE = "tmp_single_hard_identifier_endpoints"

CREATE_SPOOL_SQL = f"""
CREATE TEMP TABLE IF NOT EXISTS {SPOOL_TABLE} (
    pair_key text PRIMARY KEY,
    namespace_name text NOT NULL,
    normalized_value text NOT NULL,
    source_entity_id uuid NOT NULL,
    candidate_entity_id uuid NOT NULL,
    block_size bigint NOT NULL,
    action text NOT NULL
) ON COMMIT DROP
"""
CREATE_EXCLUSIONS_SQL = f"""
CREATE TEMP TABLE IF NOT EXISTS {EXCLUSION_TABLE} (
    pair_key text PRIMARY KEY
) ON COMMIT DROP
"""
CREATE_ENDPOINTS_SQL = f"""
CREATE TEMP TABLE IF NOT EXISTS {ENDPOINT_TABLE} (
    entity_id uuid PRIMARY KEY
) ON COMMIT DROP
"""
TRUNCATE_SPOOL_SQL = f"TRUNCATE {SPOOL_TABLE}"
TRUNCATE_EXCLUSIONS_SQL = f"TRUNCATE {EXCLUSION_TABLE}"
TRUNCATE_ENDPOINTS_SQL = f"TRUNCATE {ENDPOINT_TABLE}"
POPULATE_ENDPOINTS_SQL = f"""
INSERT INTO {ENDPOINT_TABLE} (entity_id)
SELECT source_entity_id FROM {SPOOL_TABLE}
UNION
SELECT candidate_entity_id FROM {SPOOL_TABLE}
"""
ANALYZE_ENDPOINTS_SQL = f"ANALYZE {ENDPOINT_TABLE}"
INDEX_SPOOL_SQL = (
    f"CREATE INDEX IF NOT EXISTS tmp_hard_id_source ON {SPOOL_TABLE} (source_entity_id)",
    f"CREATE INDEX IF NOT EXISTS tmp_hard_id_candidate ON {SPOOL_TABLE} (candidate_entity_id)",
    f"ANALYZE {SPOOL_TABLE}",
)
INSERT_EXCLUSION_SQL = f"""
INSERT INTO {EXCLUSION_TABLE} (pair_key)
VALUES (:pair_key)
ON CONFLICT DO NOTHING
"""
POPULATE_SPOOL_SQL = f"""
INSERT INTO {SPOOL_TABLE} (
    pair_key,
    namespace_name,
    normalized_value,
    source_entity_id,
    candidate_entity_id,
    block_size,
    action
)
SELECT
    LEAST(pair.source_entity_id::text, pair.candidate_entity_id::text)
        || ':' ||
    GREATEST(pair.source_entity_id::text, pair.candidate_entity_id::text),
    pair.namespace_name,
    pair.normalized_value,
    pair.source_entity_id,
    pair.candidate_entity_id,
    pair.block_size,
    :auto_merge_action
FROM ({_SINGLE_HARD_IDENTIFIER_CANDIDATES_SQL}) pair
WHERE NOT EXISTS (
    SELECT 1
    FROM {EXCLUSION_TABLE} exclusion
    WHERE exclusion.pair_key = (
        LEAST(pair.source_entity_id::text, pair.candidate_entity_id::text)
        || ':' ||
        GREATEST(pair.source_entity_id::text, pair.candidate_entity_id::text)
    )
)
ON CONFLICT DO NOTHING
"""
MARK_RECONCILED_SQL = f"""
UPDATE {SPOOL_TABLE} candidate
SET action = :reconciled_action
WHERE EXISTS (
    SELECT 1
    FROM entity_resolution_decisions decision
    WHERE decision.project_id = :project_id
      AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
      AND {{decision_branch_sql}}
      AND decision.entity_type_name IN (:entity_type_name, '*')
      AND decision.status = 'accepted'
      AND COALESCE(decision.resolved_outcome, decision.predicted_outcome, 'same_entity')
            = 'same_entity'
      AND decision.pair_key = candidate.pair_key
)
"""
SPOOL_STATS_SQL = f"""
SELECT
    count(*)::bigint AS candidate_pairs,
    count(DISTINCT (namespace_name, normalized_value))::bigint AS identifier_blocks,
    coalesce(max(block_size), 0)::bigint AS largest_identifier_block,
    (SELECT count(*)::bigint FROM {ENDPOINT_TABLE}) AS duplicate_entities_loaded,
    count(*) FILTER (WHERE action = :auto_merge_action)::bigint AS auto_merge,
    count(*) FILTER (WHERE action = :review_action)::bigint AS review,
    count(*) FILTER (WHERE action = :reconciled_action)::bigint AS reconciled
FROM {SPOOL_TABLE}
"""
HAS_REUSED_ENDPOINT_SQL = f"""
SELECT EXISTS (
    SELECT 1
    FROM (
        SELECT entity_id
        FROM (
            SELECT source_entity_id AS entity_id, source_entity_id AS keeper_id,
                   namespace_name, normalized_value FROM {SPOOL_TABLE}
            UNION ALL
            SELECT candidate_entity_id AS entity_id, source_entity_id AS keeper_id,
                   namespace_name, normalized_value FROM {SPOOL_TABLE}
        ) endpoints
        GROUP BY entity_id
        HAVING count(DISTINCT (keeper_id, namespace_name, normalized_value)) > 1
    ) duplicate_endpoint
) AS value
"""
HAS_AFFECTED_MEMBERSHIP_SQL = f"""
WITH RECURSIVE
{{membership_cte}}
SELECT EXISTS (
    SELECT 1
    FROM (
        SELECT membership.member_entity_id AS entity_id
        FROM effective_revision_memberships membership
        JOIN {ENDPOINT_TABLE} affected
          ON affected.entity_id = membership.member_entity_id
        UNION ALL
        SELECT membership.canonical_entity_id AS entity_id
        FROM effective_revision_memberships membership
        JOIN {ENDPOINT_TABLE} affected
          ON affected.entity_id = membership.canonical_entity_id
    ) affected_membership
) AS value
"""
HAS_DIRECT_PROTECTED_CANNOT_LINK_SQL = f"""
SELECT EXISTS (
    SELECT 1
    FROM (
        SELECT decision.id
        FROM (
            SELECT source_entity_id AS entity_id, source_entity_id AS keeper_id
            FROM {SPOOL_TABLE}
            UNION
            SELECT candidate_entity_id, source_entity_id FROM {SPOOL_TABLE}
        ) member
        JOIN entity_resolution_decisions decision
          ON decision.source_entity_id = member.entity_id
        JOIN (
            SELECT source_entity_id AS entity_id, source_entity_id AS keeper_id
            FROM {SPOOL_TABLE}
            UNION
            SELECT candidate_entity_id, source_entity_id FROM {SPOOL_TABLE}
        ) other_member
          ON other_member.entity_id = decision.candidate_entity_id
         AND other_member.keeper_id = member.keeper_id
        WHERE decision.project_id = :project_id
          AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND {{decision_branch_sql}}
          AND decision.status = 'rejected'
          AND decision.protected IS TRUE
          AND decision.resolution_disposition IS DISTINCT FROM 'auto_applied'
    ) protected_pair
) AS value
"""
HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL = f"""
SELECT EXISTS (
    SELECT 1
    FROM (
        SELECT relationship.id
        FROM {ENDPOINT_TABLE} affected
        JOIN entity_relationships relationship
          ON relationship.from_entity_id = affected.entity_id
        JOIN relationship_type_definitions definition
          ON definition.project_id = relationship.project_id
         AND definition.name = relationship.relationship_type
         AND definition.tenant_id IS NOT DISTINCT FROM relationship.tenant_id
         AND definition.deprecated_at IS NULL
        WHERE relationship.project_id = :project_id
          AND relationship.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND relationship.review_status = 'accepted'
          AND definition.from_entity_type NOT IN ('*', :entity_type_name)
          AND {branch_resource_overlay_predicate_sql("relationship", resource_kind="relationship")}
        UNION ALL
        SELECT relationship.id
        FROM {ENDPOINT_TABLE} affected
        JOIN entity_relationships relationship
          ON relationship.to_entity_id = affected.entity_id
        JOIN relationship_type_definitions definition
          ON definition.project_id = relationship.project_id
         AND definition.name = relationship.relationship_type
         AND definition.tenant_id IS NOT DISTINCT FROM relationship.tenant_id
         AND definition.deprecated_at IS NULL
        WHERE relationship.project_id = :project_id
          AND relationship.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND relationship.review_status = 'accepted'
          AND definition.to_entity_type NOT IN ('*', :entity_type_name)
          AND {branch_resource_overlay_predicate_sql("relationship", resource_kind="relationship")}
    ) incompatible_endpoint
) AS value
"""
MARK_RELATIONSHIP_COLLAPSES_SQL = f"""
UPDATE {SPOOL_TABLE} candidate
SET action = :review_action
WHERE candidate.action = :auto_merge_action
  AND EXISTS (
    SELECT 1 FROM (
      SELECT relationship.id
      FROM entity_relationships relationship
      WHERE relationship.from_entity_id = candidate.source_entity_id
        AND relationship.to_entity_id = candidate.candidate_entity_id
        AND relationship.project_id = :project_id
        AND ((:tenant_id IS NULL AND relationship.tenant_id IS NULL)
             OR relationship.tenant_id = :tenant_id)
        AND relationship.review_status = 'accepted'
        AND relationship.relationship_type != :specialization_type
        AND {branch_resource_overlay_predicate_sql("relationship", resource_kind="relationship")}
      UNION ALL
      SELECT relationship.id
      FROM entity_relationships relationship
      WHERE relationship.from_entity_id = candidate.candidate_entity_id
        AND relationship.to_entity_id = candidate.source_entity_id
        AND relationship.project_id = :project_id
        AND ((:tenant_id IS NULL AND relationship.tenant_id IS NULL)
             OR relationship.tenant_id = :tenant_id)
        AND relationship.review_status = 'accepted'
        AND relationship.relationship_type != :specialization_type
        AND {branch_resource_overlay_predicate_sql("relationship", resource_kind="relationship")}
      UNION ALL
      SELECT relationship.id
      FROM {SPOOL_TABLE} sibling
      JOIN entity_relationships relationship
        ON relationship.from_entity_id = sibling.candidate_entity_id
      JOIN {SPOOL_TABLE} other_sibling
        ON other_sibling.candidate_entity_id = relationship.to_entity_id
       AND other_sibling.source_entity_id = sibling.source_entity_id
      WHERE sibling.source_entity_id = candidate.source_entity_id
        AND sibling.candidate_entity_id != other_sibling.candidate_entity_id
        AND relationship.project_id = :project_id
        AND relationship.tenant_id IS NOT DISTINCT FROM :tenant_id
        AND relationship.review_status = 'accepted'
        AND relationship.relationship_type != :specialization_type
        AND {branch_resource_overlay_predicate_sql("relationship", resource_kind="relationship")}
    ) direct_relationship
)
RETURNING pair_key
"""
STREAM_SPOOL_SQL = f"""
SELECT
    pair_key,
    namespace_name,
    normalized_value,
    source_entity_id,
    candidate_entity_id,
    action
FROM {SPOOL_TABLE}
WHERE action != :reconciled_action
  AND (:after_pair_key IS NULL OR pair_key > :after_pair_key)
ORDER BY pair_key
LIMIT :batch_size
"""

__all__ = [
    "CREATE_EXCLUSIONS_SQL",
    "CREATE_ENDPOINTS_SQL",
    "CREATE_SPOOL_SQL",
    "ANALYZE_ENDPOINTS_SQL",
    "HAS_AFFECTED_MEMBERSHIP_SQL",
    "HAS_DIRECT_PROTECTED_CANNOT_LINK_SQL",
    "HAS_INCOMPATIBLE_ENDPOINT_REQUIREMENT_SQL",
    "HAS_REUSED_ENDPOINT_SQL",
    "INDEX_SPOOL_SQL",
    "INSERT_EXCLUSION_SQL",
    "MARK_RELATIONSHIP_COLLAPSES_SQL",
    "MARK_RECONCILED_SQL",
    "POPULATE_SPOOL_SQL",
    "POPULATE_ENDPOINTS_SQL",
    "SPOOL_STATS_SQL",
    "STREAM_SPOOL_SQL",
    "TRUNCATE_EXCLUSIONS_SQL",
    "TRUNCATE_ENDPOINTS_SQL",
    "TRUNCATE_SPOOL_SQL",
]
