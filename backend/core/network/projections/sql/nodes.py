"""Node writes for set-based network projections.

Nodes are written in two statements, one for rows the projection already has
and one for rows it lacks, the same split the edge writer uses. A single
``INSERT ... ON CONFLICT DO UPDATE`` proposes every staged row for insertion,
so each row's BEFORE INSERT triggers (``lodge_record_access`` and the
cross-project node stamp) ran for the whole graph on every rebuild, existing
rows included, and on a large project that alone outran the stage deadline.
Both triggers fire on UPDATE only
when the access or ownership columns change, which a node refresh never
touches, so an UPDATE of the changed rows skips them, and the INSERT proposes
only the rows that are new.
"""

from __future__ import annotations

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

_RANKED_NODES = "network_graph_projection_ranked_nodes"

# Degree, community and level-of-detail rank come from the entity and degree
# stages. The golden-angle spiral position is computed for every row but only
# written for new ones: a node keeps its layout across refreshes.
_STAGE_RANKED_NODES_SQL = text(
    f"""
    CREATE TEMP TABLE {_RANKED_NODES} ON COMMIT DROP AS
    WITH ranked_nodes AS (
        SELECT
            ee.id AS entity_id,
            COALESCE(dc.degree, 0)::integer AS degree,
            mod(
                (hashtextextended(ee.entity_type, 9176) & 9223372036854775807),
                1000000000
            )::integer AS community,
            mod(
                (hashtextextended(ee.id::text, 9177) & 9223372036854775807),
                32768
            )::integer
            + (65535 - least(COALESCE(dc.degree, 0), 65535)) * 32768
            AS lod_rank,
            row_number() OVER (
                ORDER BY
                    COALESCE(dc.degree, 0) DESC,
                    ee.mention_count DESC,
                    ee.updated_at DESC NULLS LAST,
                    ee.id ASC
            ) - 1 AS layout_index,
            count(*) OVER () AS total_nodes
        FROM network_graph_projection_entities_stage ee
        LEFT JOIN network_graph_projection_degree_stage dc ON dc.entity_id = ee.id
    ),
    placed_nodes AS (
        SELECT
            rn.*,
            greatest(720.0, sqrt(rn.total_nodes::float8) * 68.0)
            * sqrt(rn.layout_index::float8 / greatest(rn.total_nodes - 1, 1)::float8)
            AS radius,
            rn.layout_index::float8 * 2.399963229728653 AS angle
        FROM ranked_nodes rn
    )
    SELECT
        rn.entity_id,
        CASE WHEN rn.total_nodes <= 1 THEN 0.0
             ELSE round((rn.radius * cos(rn.angle))::numeric, 3)::float8 END AS x,
        CASE WHEN rn.total_nodes <= 1 THEN 0.0
             ELSE round((rn.radius * sin(rn.angle))::numeric, 3)::float8 END AS y,
        rn.degree,
        least(rn.degree, 1000)::float8 / 1000.0 AS pagerank,
        0.0::float8 AS betweenness,
        rn.community::integer AS community,
        rn.lod_rank::integer AS lod_rank
    FROM placed_nodes rn
    """
)

_UPDATE_CHANGED_NODES_SQL = text(
    f"""
    UPDATE network_graph_projection_nodes node
    SET degree = ranked.degree,
        pagerank = ranked.pagerank,
        betweenness = ranked.betweenness,
        community = ranked.community,
        lod_rank = ranked.lod_rank,
        updated_at = now()
    FROM {_RANKED_NODES} ranked
    WHERE node.projection_id = :projection_id
      AND node.entity_id = ranked.entity_id
      AND (
        node.degree IS DISTINCT FROM ranked.degree
        OR node.pagerank IS DISTINCT FROM ranked.pagerank
        OR node.betweenness IS DISTINCT FROM ranked.betweenness
        OR node.community IS DISTINCT FROM ranked.community
        OR node.lod_rank IS DISTINCT FROM ranked.lod_rank
      )
    """
).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))

_INSERT_MISSING_NODES_SQL = text(
    f"""
    INSERT INTO network_graph_projection_nodes (
        id, tenant_id, created_at, updated_at, projection_id, entity_id,
        x, y, degree, pagerank, betweenness, community, lod_rank
    )
    SELECT gen_random_uuid(), :tenant_id, now(), now(), :projection_id, ranked.entity_id,
           ranked.x, ranked.y, ranked.degree, ranked.pagerank, ranked.betweenness,
           ranked.community, ranked.lod_rank
    FROM {_RANKED_NODES} ranked
    WHERE NOT EXISTS (
        SELECT 1
        FROM network_graph_projection_nodes existing
        WHERE existing.projection_id = :projection_id
          AND existing.entity_id = ranked.entity_id
    )
    """
).bindparams(
    bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
    bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
)


def write_projection_nodes(session: Session, params: dict[str, object]) -> None:
    """Rank the staged entities, refresh changed node rows, and add new ones."""

    session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{_RANKED_NODES}"))
    session.execute(_STAGE_RANKED_NODES_SQL)
    session.execute(text(f"ANALYZE {_RANKED_NODES}"))
    session.execute(_UPDATE_CHANGED_NODES_SQL, params)
    session.execute(_INSERT_MISSING_NODES_SQL, params)


__all__ = ["write_projection_nodes"]
