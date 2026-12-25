"""Rank duplicate name groups by how much adjudication they actually cost.

Ranked by PAIR CONTRIBUTION, not frequency. Candidate generation is quadratic in
group size, so the two orderings differ sharply: a name on 200 records costs
19,900 comparisons while one on 20 costs 190. Sorting by count hides where the
budget goes.

The report is a suggestion surface, never an automatic rule source. The same
ranking that puts "CIA" at the top also puts "Headquarters" near it -- frequent
precisely because it denotes a different organisation in every document. Only a
reader can tell those apart, so this returns evidence and lets a human or an
agent decide.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalized_name_sql,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    candidate_type_scope,
    type_scope_predicate,
)

# Sample contexts shown per group so a reviewer can judge without leaving the
# report. Bounded: this is a decision aid, not a data export.
SAMPLE_CONTEXTS = 3

# Blocking expands a name block only up to this size, so a group of 5,000 does
# NOT cost 12.5M comparisons. Costing it uncapped would overstate the saving
# for exactly the largest groups the report ranks first.
DEFAULT_MAX_BLOCK_SIZE = 200


def name_group_report(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    limit: int = 50,
    offset: int = 0,
    rules: dict[str, dict[str, Any]] | None = None,
    max_block_size: int = DEFAULT_MAX_BLOCK_SIZE,
) -> dict[str, Any]:
    """Duplicate name groups for one entity type, most costly first.

    ``pairwise`` is what the adjudicator would spend on the group today.
    ``spanning`` is what a ``same_entity`` rule costs instead: merging is
    transitive, so linking N records needs N-1 edges, not N*(N-1)/2 comparisons.
    The gap between those two numbers is the whole point of the feature.
    """

    scope = candidate_type_scope(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type_name,
    )
    if scope.is_empty:
        return {
            "entity_type_name": entity_type_name,
            "duplicate_groups": 0,
            "total_pairwise": 0,
            "listed_groups": 0,
            "offset": offset,
            "groups": [],
        }

    by_name = rules or {}
    rows = session.execute(
        text(
            f"""
            WITH active AS (
                SELECT
                    e.id,
                    e.canonical_name,
                    left(coalesce(e.context_summary, ''), 160) AS context_sample,
                    NULLIF({normalized_name_sql("e.canonical_name")}, '') AS normalized_name
                FROM entities e
                WHERE e.project_id = :project_id
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
                  AND {type_scope_predicate("e")}
                  AND e.archived_at IS NULL
            ),
            ranked AS (
                SELECT
                    normalized_name,
                    canonical_name,
                    context_sample,
                    -- Bounds the sample BEFORE aggregating, because a trailing
                    -- array slice puts a colon in front of the bound and
                    -- text() reads that as a bind parameter. It scans SQL
                    -- comments too, so this note avoids writing one.
                    row_number() OVER (
                        PARTITION BY normalized_name
                        ORDER BY (context_sample <> '') DESC, id
                    ) AS context_rank
                FROM active
                WHERE normalized_name IS NOT NULL
            ),
            groups AS (
                SELECT
                    normalized_name,
                    count(*)::bigint AS record_count,
                    least(count(*), :max_block_size)::bigint AS blocked_count,
                    min(canonical_name) AS display_name,
                    array_remove(
                        array_agg(context_sample) FILTER (
                            WHERE context_rank <= {SAMPLE_CONTEXTS}
                              AND context_sample <> ''
                        ),
                        NULL
                    ) AS sample_contexts
                FROM ranked
                GROUP BY normalized_name
                HAVING count(*) > 1
            ),
            scored AS (
              SELECT
                g.normalized_name,
                g.display_name,
                g.record_count,
                (g.blocked_count * (g.blocked_count - 1) / 2)::bigint AS pairwise,
                (g.record_count - 1)::bigint AS spanning,
                g.sample_contexts,
                sum(g.blocked_count * (g.blocked_count - 1) / 2) OVER (
                    ORDER BY
                        (g.blocked_count * (g.blocked_count - 1) / 2) DESC,
                        g.normalized_name
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                )::bigint AS cumulative_pairwise
              FROM groups g
            ),
            totals AS (
              SELECT
                coalesce(sum(pairwise), 0)::bigint AS total_pairwise,
                count(*)::bigint AS total_groups
              FROM scored
            ),
            page AS (
              SELECT *
              FROM scored
              ORDER BY pairwise DESC, normalized_name
              LIMIT :limit
              OFFSET :offset
            )
            SELECT page.*, totals.total_pairwise, totals.total_groups
            FROM totals
            LEFT JOIN page ON true
            ORDER BY page.pairwise DESC, page.normalized_name
            """
        ),
        {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id) if tenant_id else None,
            "entity_type": entity_type_name,
            "limit": limit,
            "offset": offset,
            "max_block_size": max_block_size,
            **scope.sql_params(),
        },
    ).all()

    total_pairwise = int(rows[0].total_pairwise) if rows else 0
    total_groups = int(rows[0].total_groups) if rows else 0

    groups: list[dict[str, Any]] = []
    for row in rows:
        if row.normalized_name is None:
            continue
        groups.append(
            {
                "normalized_name": row.normalized_name,
                "display_name": row.display_name,
                "record_count": int(row.record_count),
                "pairwise": int(row.pairwise),
                "spanning": int(row.spanning),
                "share_of_total": round(int(row.pairwise) / total_pairwise, 4)
                if total_pairwise
                else 0.0,
                "cumulative_share": round(int(row.cumulative_pairwise) / total_pairwise, 4)
                if total_pairwise
                else 0.0,
                "sample_contexts": list(row.sample_contexts or []),
                "rule_decision": (by_name.get(row.normalized_name) or {}).get("decision"),
            }
        )

    return {
        "entity_type_name": entity_type_name,
        "duplicate_groups": total_groups,
        # What the adjudicator faces with no rules at all.
        "total_pairwise": total_pairwise,
        # `limit` truncates the LISTING, never the totals above -- a report that
        # silently narrowed its own denominator would understate the saving and
        # make the top rows look more decisive than they are.
        "listed_groups": len(groups),
        "offset": offset,
        "groups": groups,
    }
