"""SQL text for set-based candidate-pair blocking.

Every block lane (exact normalised name, weak identifier, configured property)
is one CTE in ``all_blocks``; the rows query expands
eligible blocks into pairs and the stats query sizes them. Both share
``_blocks_cte_sql`` so the two can never disagree about what a block is.
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePool,
    CandidatePools,
    tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.candidates.property_blocking import (
    property_blocks_sql,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalized_name_sql,
)


def _active_entities_sql(pools: CandidatePools) -> str:
    def pool_rows(pool: CandidatePool, side: int) -> str:
        return f"""
            SELECT
                e.id,{pools.side_column_sql(side)}
                e.properties::jsonb AS properties,
                NULLIF(
                    {normalized_name_sql("e.canonical_name")},
                    ''
                ) AS normalized_name
            FROM entities e
            WHERE {pool.entity_predicate("e")}"""

    return pools.union_rows_sql(pool_rows)


def _blocks_cte_sql(include_weak_identifier_blocks: bool, pools: CandidatePools) -> str:
    return f"""
        WITH active_entities AS ({_active_entities_sql(pools)}
        ),
        name_blocks AS (
            SELECT
                'name:' || normalized_name AS block_key,
                {pools.block_members_sql("id")},
                'canonical_name_normalized'::text AS block_type
            FROM active_entities
            WHERE normalized_name IS NOT NULL
            GROUP BY normalized_name
            HAVING {pools.block_having_sql("id")}{_shard_having_sql("normalized_name")}
        ),
        weak_blocks AS (
            {_weak_blocks_sql(include_weak_identifier_blocks, pools)}
        ),
        property_blocks AS (
            {property_blocks_sql(pools)}
        ),
        all_blocks AS (
            SELECT * FROM name_blocks
            UNION ALL
            SELECT * FROM weak_blocks
            UNION ALL
            SELECT * FROM property_blocks
        )"""


def _blocked_pair_stats_sql(
    include_weak_identifier_blocks: bool,
    *,
    include_oversized_bridges: bool,
    pools: CandidatePools,
) -> str:
    _refuse_bipartite_bridges(pools, include_oversized_bridges)
    bridge_stats_sql = (
        """
            count(*) FILTER (WHERE block_size > :max_block_size)::bigint
                AS oversized_bridge_blocks,
            COALESCE(
                sum(
                    CASE
                        WHEN block_size <= :oversized_bridge_fanout
                            THEN (block_size * (block_size - 1)) / 2
                        ELSE (block_size * :oversized_bridge_fanout)
                             - ((:oversized_bridge_fanout * (:oversized_bridge_fanout + 1)) / 2)
                    END
                ) FILTER (WHERE block_size > :max_block_size),
                0
            )::bigint AS oversized_bridge_pair_upper_bound
        """
        if include_oversized_bridges
        else """
            0::bigint AS oversized_bridge_blocks,
            0::bigint AS oversized_bridge_pair_upper_bound
        """
    )
    return f"""
        {_blocks_cte_sql(include_weak_identifier_blocks, pools)}
        SELECT
            count(*) FILTER (
                WHERE block_size BETWEEN 2 AND :max_block_size
            )::bigint AS eligible_blocks,
            count(*) FILTER (
                WHERE block_size BETWEEN 2 AND :max_block_size
                  AND block_type = 'canonical_name_normalized'
            )::bigint AS name_blocks,
            count(*) FILTER (
                WHERE block_size BETWEEN 2 AND :max_block_size
                  AND block_type = 'weak_identifier'
            )::bigint AS weak_identifier_blocks,
            count(*) FILTER (
                WHERE block_size BETWEEN 2 AND :max_block_size
                  AND block_type = 'conflicting_property'
            )::bigint AS property_blocks,
            count(*) FILTER (WHERE block_size > :max_block_size)::bigint AS oversized_blocks,
            count(*) FILTER (
                WHERE block_size > :max_block_size
                  AND block_type = 'canonical_name_normalized'
            )::bigint AS oversized_name_blocks,
            count(*) FILTER (
                WHERE block_size > :max_block_size
                  AND block_type = 'weak_identifier'
            )::bigint AS oversized_weak_identifier_blocks,
            count(*) FILTER (
                WHERE block_size > :max_block_size
                  AND block_type = 'conflicting_property'
            )::bigint AS oversized_property_blocks,
            COALESCE(
                sum({pools.block_pair_count_sql()}) FILTER (
                    WHERE block_size BETWEEN 2 AND :max_block_size
                ),
                0
            )::bigint AS block_candidate_pair_upper_bound,
            {bridge_stats_sql}
        FROM all_blocks
    """


def _blocked_pair_rows_sql(
    include_weak_identifier_blocks: bool,
    *,
    include_oversized_bridges: bool,
    pools: CandidatePools,
) -> str:
    _refuse_bipartite_bridges(pools, include_oversized_bridges)
    bridge_blocks_sql = (
        "SELECT * FROM all_blocks WHERE block_size > :max_block_size"
        if include_oversized_bridges
        else "SELECT * FROM all_blocks WHERE false"
    )
    return f"""
        {_blocks_cte_sql(include_weak_identifier_blocks, pools)},
        eligible_blocks AS (
            SELECT * FROM all_blocks WHERE block_size BETWEEN 2 AND :max_block_size
        ),
        oversized_bridge_blocks AS (
            {bridge_blocks_sql}
        ),
        full_block_candidate_pairs AS (
            SELECT DISTINCT
                LEAST(left_entity.entity_id, right_entity.entity_id) AS left_id,
                GREATEST(left_entity.entity_id, right_entity.entity_id) AS right_id,
                LEAST(left_entity.entity_id, right_entity.entity_id)::text
                    || ':'
                    || GREATEST(left_entity.entity_id, right_entity.entity_id)::text AS pair_key
            FROM eligible_blocks block
            {pools.block_pairs_join_sql()}
        ),
        oversized_bridge_candidate_pairs AS (
            SELECT DISTINCT
                LEAST(left_entity.entity_id, right_entity.entity_id) AS left_id,
                GREATEST(left_entity.entity_id, right_entity.entity_id) AS right_id,
                LEAST(left_entity.entity_id, right_entity.entity_id)::text
                    || ':'
                    || GREATEST(left_entity.entity_id, right_entity.entity_id)::text AS pair_key
            FROM oversized_bridge_blocks block
            CROSS JOIN LATERAL unnest(block.entity_ids)
                WITH ORDINALITY AS left_entity(entity_id, left_ord)
            JOIN LATERAL unnest(block.entity_ids)
                WITH ORDINALITY AS right_entity(entity_id, right_ord)
              ON right_entity.right_ord > left_entity.left_ord
             AND right_entity.right_ord <= left_entity.left_ord + :oversized_bridge_fanout
        ),
        candidate_pairs AS (
            SELECT * FROM full_block_candidate_pairs
            UNION
            SELECT * FROM oversized_bridge_candidate_pairs
        )
        {_pair_rows_select_sql(pools)}
    """


def _pair_rows_select_sql(pools: CandidatePools) -> str:
    """The shard's pair rows; a bipartite pass adds its oversized blocks' sources.

    A source row carries only ``oversized_source_id``: that record was not
    compared with every neighbour sharing the block's key.
    """

    pairs = """SELECT pair_key, left_id, right_id
        FROM candidate_pairs
        ORDER BY pair_key
        LIMIT :pair_limit"""
    if not pools.bipartite:
        return pairs
    return f"""SELECT pair_key, left_id, right_id, NULL::uuid AS oversized_source_id
        FROM ({pairs}) limited_pairs
        UNION ALL
        SELECT DISTINCT NULL::text, NULL::uuid, NULL::uuid, oversized.source_id
        FROM all_blocks
        CROSS JOIN LATERAL unnest(all_blocks.entity_ids) AS oversized(source_id)
        WHERE all_blocks.block_size > :max_block_size"""


def _refuse_bipartite_bridges(pools: CandidatePools, include_oversized_bridges: bool) -> None:
    # A bridge chains an oversized block's members to their ordinal neighbours,
    # which pairs records of one side; a bipartite pass reports the block instead.
    if pools.bipartite and include_oversized_bridges:
        raise ValueError("oversized-block bridges do not apply to a bipartite pass")


def _weak_blocks_sql(include_weak_identifier_blocks: bool, pools: CandidatePools) -> str:
    if not include_weak_identifier_blocks:
        neighbour_ids = (
            "\n                ARRAY[]::uuid[] AS neighbour_ids," if pools.bipartite else ""
        )
        return f"""
            SELECT
                NULL::text AS block_key,
                ARRAY[]::uuid[] AS entity_ids,{neighbour_ids}
                0::bigint AS block_size,
                'weak_identifier'::text AS block_type
            WHERE false
        """
    weak_shard = _shard_having_sql("c.namespace_name || ':' || c.normalized_value")

    def claims(pool: CandidatePool, side: int) -> str:
        return f"""
        SELECT c.namespace_name, c.normalized_value, {pools.side_column_sql(side)} e.id
        FROM entity_identifier_claims c
        JOIN entities e ON e.id = c.entity_id
        WHERE c.project_id = :{pool.bind("project_id")}
          AND {tenant_predicate_sql("c")}
          AND {pool.row_visibility_sql("c", table="entity_identifier_claims")}
          AND {pool.entity_predicate("e")}
          AND c.revoked_at IS NULL
          AND c.entity_id IS NOT NULL
          AND c.namespace_name = ANY(:weak_namespaces)"""

    return f"""
        SELECT
            'weak:' || namespace_name || ':' || normalized_value AS block_key,
            {pools.block_members_sql("id", distinct=True)},
            'weak_identifier'::text AS block_type
        FROM ({pools.union_rows_sql(claims)}
        ) c
        GROUP BY namespace_name, normalized_value
        HAVING {pools.block_having_sql("id", distinct=True)}{weak_shard}
    """


def _shard_having_sql(key_expr: str) -> str:
    """A HAVING fragment that keeps a whole block in one shard.

    Sharding is keyed on the BLOCK key, not the entity id, so every
    candidate pair in a block stays inside one shard and per-shard SQL
    blocking is recall-exact. ``:shard_count = 1`` short-circuits to no
    sharding.
    """

    return (
        " AND (:shard_count = 1 OR "
        f"(((hashtext({key_expr}) % :shard_count) + :shard_count) % :shard_count) "
        "= :shard_index)"
    )
