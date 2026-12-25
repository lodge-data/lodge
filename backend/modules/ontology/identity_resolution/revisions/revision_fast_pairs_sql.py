"""SQL text for the set-based disjoint-pair membership fast path."""

from __future__ import annotations

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    same_scope_sql,
)
from backend.modules.ontology.identity_resolution.revisions.relationship_roles import (
    requirement_rows_sql,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_ranking import (
    survivor_precedes_sql,
)

_CREATE_PAIR_INPUT_TABLE_SQL = """
CREATE TEMP TABLE IF NOT EXISTS tmp_entity_graph_disjoint_pair_inputs (
    decision_id uuid PRIMARY KEY,
    left_entity_id uuid NOT NULL,
    right_entity_id uuid NOT NULL
) ON COMMIT DROP
"""

_TRUNCATE_PAIR_INPUT_TABLE_SQL = "TRUNCATE tmp_entity_graph_disjoint_pair_inputs"
_ANALYZE_PAIR_INPUT_TABLE_SQL = "ANALYZE tmp_entity_graph_disjoint_pair_inputs"
_PAIR_ENTITY_TYPES_SQL = """
SELECT entity.entity_type
FROM tmp_entity_graph_disjoint_pair_inputs pair_input
JOIN entities entity ON entity.id = pair_input.left_entity_id
UNION
SELECT entity.entity_type
FROM tmp_entity_graph_disjoint_pair_inputs pair_input
JOIN entities entity ON entity.id = pair_input.right_entity_id
"""
_HAS_CROSS_TYPE_PAIR_SQL = """
SELECT EXISTS (
    SELECT 1
    FROM tmp_entity_graph_disjoint_pair_inputs pair_input
    JOIN entities left_entity ON left_entity.id = pair_input.left_entity_id
    JOIN entities right_entity ON right_entity.id = pair_input.right_entity_id
    WHERE left_entity.entity_type != right_entity.entity_type
) AS value
"""
_INDEX_PAIR_INPUT_TABLE_SQL = (
    """
    CREATE INDEX IF NOT EXISTS tmp_entity_graph_disjoint_pair_inputs_left_entity_idx
    ON tmp_entity_graph_disjoint_pair_inputs (left_entity_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS tmp_entity_graph_disjoint_pair_inputs_right_entity_idx
    ON tmp_entity_graph_disjoint_pair_inputs (right_entity_id)
    """,
)

_INSERT_PAIR_INPUT_SQL = """
INSERT INTO tmp_entity_graph_disjoint_pair_inputs (
    decision_id,
    left_entity_id,
    right_entity_id
) VALUES (
    :decision_id,
    :left_entity_id,
    :right_entity_id
)
"""


def _pair_side_columns(side: str) -> dict[str, str]:
    """The columns of ``ranked_pairs`` that rank one side of the pair."""

    return {
        "relationship_penalty": f"{side}_relationship_penalty",
        "type_depth": f"{side}_type_depth",
        "mention_count": f"{side}_mention_score",
        "source_document_count": f"{side}_source_document_count",
        "created_at": f"{side}_created_at",
        "entity_id": f"{side}_entity_id",
    }


_PAIR_REQUIREMENT_ROWS_SQL = requirement_rows_sql(
    "{column} IN (SELECT entity_id FROM pair_entities)"
)
_LEFT_PRECEDES_SQL = survivor_precedes_sql(_pair_side_columns("left"), _pair_side_columns("right"))

_INSERT_PAIR_MEMBERSHIPS_SQL = f"""
WITH active_pairs AS (
    SELECT
        pair_input.decision_id,
        left_entity.id AS left_entity_id,
        left_entity.entity_type AS left_entity_type,
        left_entity.canonical_name AS left_canonical_name,
        left_entity.aliases AS left_aliases,
        left_entity.properties AS left_properties,
        left_entity.mention_count AS left_mention_count,
        left_entity.source_documents AS left_source_documents,
        left_entity.created_at AS left_created_at,
        COALESCE(left_entity.mention_count, 0) AS left_mention_score,
        COALESCE(cardinality(left_entity.source_documents), 0)
            AS left_source_document_count,
        right_entity.id AS right_entity_id,
        right_entity.entity_type AS right_entity_type,
        right_entity.canonical_name AS right_canonical_name,
        right_entity.aliases AS right_aliases,
        right_entity.properties AS right_properties,
        right_entity.mention_count AS right_mention_count,
        right_entity.source_documents AS right_source_documents,
        right_entity.created_at AS right_created_at,
        COALESCE(right_entity.mention_count, 0) AS right_mention_score,
        COALESCE(cardinality(right_entity.source_documents), 0)
            AS right_source_document_count
    FROM tmp_entity_graph_disjoint_pair_inputs pair_input
    JOIN entities left_entity
      ON left_entity.id = pair_input.left_entity_id
     AND left_entity.project_id = :project_id
     AND left_entity.archived_at IS NULL
     AND (
          {main_owned_sql("left_entity", table="entities")}
          OR {branch_owned_sql("left_entity", table="entities")}
     )
     AND ((:tenant_id IS NULL AND left_entity.tenant_id IS NULL)
          OR left_entity.tenant_id = :tenant_id)
    JOIN entities right_entity
      ON right_entity.id = pair_input.right_entity_id
     AND right_entity.project_id = :project_id
     AND right_entity.archived_at IS NULL
     AND (
          {main_owned_sql("right_entity", table="entities")}
          OR {branch_owned_sql("right_entity", table="entities")}
     )
     AND ((:tenant_id IS NULL AND right_entity.tenant_id IS NULL)
          OR right_entity.tenant_id = :tenant_id)
),
pair_entities AS (
    -- Type depth is equal for a same-type pair, and so is the penalty (both
    -- sides hold the same requirements and have the same type), so the
    -- requirement scan runs only for pairs of different types.
    SELECT active_pair.decision_id, side.entity_id
    FROM active_pairs active_pair
    CROSS JOIN LATERAL (
        VALUES (active_pair.left_entity_id), (active_pair.right_entity_id)
    ) AS side(entity_id)
    WHERE active_pair.left_entity_type != active_pair.right_entity_type
),
requirement_counts AS (
    -- The same roles the component path reads, counted per pair and type so
    -- a hub entity's thousands of relationships collapse to a few rows
    -- before anything is compared.
    SELECT
        pair_entity.decision_id,
        lower(btrim(requirement.required_type)) AS required_type,
        count(*) AS role_count
    FROM pair_entities pair_entity
    JOIN ({_PAIR_REQUIREMENT_ROWS_SQL}) requirement
      ON requirement.entity_id = pair_entity.entity_id
    GROUP BY pair_entity.decision_id, lower(btrim(requirement.required_type))
),
type_compatibility AS (
    SELECT compatible.key AS entity_type, required.required_type
    FROM jsonb_each(CAST(:compatible_types AS jsonb)) AS compatible(key, value)
    CROSS JOIN LATERAL jsonb_array_elements_text(compatible.value) AS required(required_type)
),
pair_penalties AS (
    SELECT
        requirement.decision_id,
        sum(requirement.role_count) FILTER (WHERE NOT EXISTS (
            SELECT 1 FROM type_compatibility compatible
            WHERE compatible.entity_type = active_pair.left_entity_type
              AND compatible.required_type = requirement.required_type
        ))::bigint AS left_penalty,
        sum(requirement.role_count) FILTER (WHERE NOT EXISTS (
            SELECT 1 FROM type_compatibility compatible
            WHERE compatible.entity_type = active_pair.right_entity_type
              AND compatible.required_type = requirement.required_type
        ))::bigint AS right_penalty
    FROM requirement_counts requirement
    JOIN active_pairs active_pair ON active_pair.decision_id = requirement.decision_id
    GROUP BY requirement.decision_id
),
ranked_pairs AS (
    SELECT
        active_pairs.*,
        COALESCE(pair_penalties.left_penalty, 0) AS left_relationship_penalty,
        COALESCE(pair_penalties.right_penalty, 0) AS right_relationship_penalty,
        COALESCE((CAST(:type_depths AS jsonb) ->> active_pairs.left_entity_type)::int, 0)
            AS left_type_depth,
        COALESCE((CAST(:type_depths AS jsonb) ->> active_pairs.right_entity_type)::int, 0)
            AS right_type_depth
    FROM active_pairs
    LEFT JOIN pair_penalties ON pair_penalties.decision_id = active_pairs.decision_id
),
scored_pairs AS (
    -- The one ranking, generated from survivor_ranking.SURVIVOR_RANK_CRITERIA.
    SELECT
        ranked_pairs.*,
        ({_LEFT_PRECEDES_SQL}) AS left_is_canonical
    FROM ranked_pairs
),
eligible_pairs AS (
    SELECT *
    FROM scored_pairs
    WHERE (SELECT count(*)::bigint FROM scored_pairs) = :expected_pair_count
),
member_entities AS (
    SELECT
        decision_id,
        CASE
            WHEN left_is_canonical THEN left_entity_id
            ELSE right_entity_id
        END AS canonical_entity_id,
        CASE
            WHEN left_is_canonical THEN right_entity_id
            ELSE left_entity_id
        END AS member_entity_id,
        jsonb_build_object(
            'id',
                CASE
                    WHEN left_is_canonical THEN right_entity_id::text
                    ELSE left_entity_id::text
                END,
            'entity_type',
                CASE
                    WHEN left_is_canonical THEN right_entity_type
                    ELSE left_entity_type
                END,
            'canonical_name',
                CASE
                    WHEN left_is_canonical THEN right_canonical_name
                    ELSE left_canonical_name
                END,
            'aliases',
                CASE
                    WHEN left_is_canonical THEN COALESCE(to_jsonb(right_aliases), '[]'::jsonb)
                    ELSE COALESCE(to_jsonb(left_aliases), '[]'::jsonb)
                END,
            'properties',
                CASE
                    WHEN left_is_canonical THEN COALESCE(right_properties::jsonb, '{{}}'::jsonb)
                    ELSE COALESCE(left_properties::jsonb, '{{}}'::jsonb)
                END,
            'mention_count',
                CASE
                    WHEN left_is_canonical THEN right_mention_count
                    ELSE left_mention_count
                END,
            'source_documents',
                CASE
                    WHEN left_is_canonical
                    THEN COALESCE(to_jsonb(right_source_documents), '[]'::jsonb)
                    ELSE COALESCE(to_jsonb(left_source_documents), '[]'::jsonb)
                END
        ) AS entity_snapshot
    FROM eligible_pairs
),
upserted AS (
    INSERT INTO entity_graph_revision_memberships (
        id,
        tenant_id,
        created_at,
        updated_at,
        project_id,
        project_branch_id,
        revision_id,
        canonical_entity_id,
        member_entity_id,
        membership_status,
        source_decision_id,
        entity_snapshot
    )
    SELECT
        gen_random_uuid(),
        :tenant_id,
        :timestamp,
        :timestamp,
        :project_id,
        :project_branch_id,
        :revision_id,
        member_entities.canonical_entity_id,
        member_entities.member_entity_id,
        'merged',
        member_entities.decision_id,
        member_entities.entity_snapshot
    FROM member_entities
    RETURNING 1
)
SELECT count(*)::bigint AS inserted_count FROM upserted
"""

_INSERT_DECISION_PAIR_INPUT_SQL = f"""
INSERT INTO tmp_entity_graph_disjoint_pair_inputs (
    decision_id,
    left_entity_id,
    right_entity_id
)
SELECT
    decision.id AS decision_id,
    decision.winner_entity_id AS left_entity_id,
    decision.retired_entity_id AS right_entity_id
FROM entity_resolution_decisions decision
WHERE decision.resolution_run_id IN :source_run_ids
  AND decision.status = :accepted_status
  AND decision.project_id = :project_id
  AND {
    same_scope_sql(
        "decision.project_branch_id",
        ":project_branch_id",
        left_table="entity_resolution_decisions",
    )
}
  AND ((:tenant_id IS NULL AND decision.tenant_id IS NULL)
       OR decision.tenant_id = :tenant_id)
  AND decision.winner_entity_id IS NOT NULL
  AND decision.retired_entity_id IS NOT NULL
ON CONFLICT DO NOTHING
"""

_DECISION_PAIR_INPUT_STATS_SQL = """
WITH pair_count AS (
    SELECT count(*)::bigint AS value
    FROM tmp_entity_graph_disjoint_pair_inputs
),
duplicate_retired AS (
    SELECT 1
    FROM tmp_entity_graph_disjoint_pair_inputs
    GROUP BY right_entity_id
    HAVING count(*) > 1
    LIMIT 1
),
retired_also_winner AS (
    SELECT 1
    FROM tmp_entity_graph_disjoint_pair_inputs retired
    JOIN tmp_entity_graph_disjoint_pair_inputs winner
      ON winner.left_entity_id = retired.right_entity_id
    LIMIT 1
)
SELECT
    pair_count.value AS pair_count,
    EXISTS (SELECT 1 FROM duplicate_retired) AS has_duplicate_retired_entity,
    EXISTS (SELECT 1 FROM retired_also_winner) AS has_retired_also_winner
FROM pair_count
"""

_INSERT_DECISION_PAIR_MEMBERSHIPS_SQL = f"""
WITH active_pairs AS (
    SELECT
        pair_input.decision_id,
        pair_input.left_entity_id AS canonical_entity_id,
        member_entity.id AS member_entity_id,
        member_entity.entity_type,
        member_entity.canonical_name,
        member_entity.aliases,
        member_entity.properties,
        member_entity.mention_count,
        member_entity.source_documents
    FROM tmp_entity_graph_disjoint_pair_inputs pair_input
    JOIN entities canonical_entity
      ON canonical_entity.id = pair_input.left_entity_id
     AND canonical_entity.project_id = :project_id
     AND canonical_entity.archived_at IS NULL
     AND (
          {main_owned_sql("canonical_entity", table="entities")}
          OR {branch_owned_sql("canonical_entity", table="entities")}
     )
     AND ((:tenant_id IS NULL AND canonical_entity.tenant_id IS NULL)
          OR canonical_entity.tenant_id = :tenant_id)
    JOIN entities member_entity
      ON member_entity.id = pair_input.right_entity_id
     AND member_entity.project_id = :project_id
     AND member_entity.archived_at IS NULL
     AND (
          {main_owned_sql("member_entity", table="entities")}
          OR {branch_owned_sql("member_entity", table="entities")}
     )
     AND ((:tenant_id IS NULL AND member_entity.tenant_id IS NULL)
          OR member_entity.tenant_id = :tenant_id)
),
eligible_pairs AS (
    SELECT *
    FROM active_pairs
    WHERE (SELECT count(*)::bigint FROM active_pairs) = :expected_pair_count
),
member_entities AS (
    SELECT
        decision_id,
        canonical_entity_id,
        member_entity_id,
        jsonb_build_object(
            'id', member_entity_id::text,
            'entity_type', entity_type,
            'canonical_name', canonical_name,
            'aliases', COALESCE(to_jsonb(aliases), '[]'::jsonb),
            'properties', COALESCE(properties::jsonb, '{{}}'::jsonb),
            'mention_count', mention_count,
            'source_documents', COALESCE(to_jsonb(source_documents), '[]'::jsonb)
        ) AS entity_snapshot
    FROM eligible_pairs
),
upserted AS (
    INSERT INTO entity_graph_revision_memberships (
        id,
        tenant_id,
        created_at,
        updated_at,
        project_id,
        project_branch_id,
        revision_id,
        canonical_entity_id,
        member_entity_id,
        membership_status,
        source_decision_id,
        entity_snapshot
    )
    SELECT
        gen_random_uuid(),
        :tenant_id,
        :timestamp,
        :timestamp,
        :project_id,
        :project_branch_id,
        :revision_id,
        member_entities.canonical_entity_id,
        member_entities.member_entity_id,
        'merged',
        member_entities.decision_id,
        member_entities.entity_snapshot
    FROM member_entities
    RETURNING 1
)
SELECT count(*)::bigint AS inserted_count FROM upserted
"""
