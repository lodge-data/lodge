"""Semantic projection collectors for ontology path audits."""

from __future__ import annotations

from time import perf_counter
from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.projection.semantic_support_quality import (
    semantic_fact_lift_support_quality,
)
from backend.modules.ontology.e2e_path_audit.shared import (
    DETERMINISTIC_PROJECTOR_KEYS,
    jsonb_locator_present_sql,
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
)


def semantic_projection_payload(
    session: Session,
    project: Project,
    *,
    limit: int,
    relationship_contribution_summary: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    stage_timings: dict[str, float] = {}
    non_llm_counts = _timed(
        stage_timings,
        "non_llm_relationship_contributions",
        lambda: _non_llm_relationship_counts(
            session,
            project,
            limit=limit,
            relationship_contribution_summary=relationship_contribution_summary,
        ),
    )
    semantic_lift_counts = _timed(
        stage_timings,
        "semantic_fact_lift_contributions",
        lambda: rows(
            session,
            f"""
        WITH semantic_contributions AS (
            SELECT
                relationship_type,
                relationship_id,
                evidence_locator,
                evidence_summary
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.status = 'active'
              AND (
                c.projector_id = :semantic_key
                OR c.projector_id LIKE :semantic_prefix
              )
        ),
        relationship_support AS (
            SELECT
                relationship_type,
                relationship_id,
                count(*)::bigint AS support_rows
            FROM semantic_contributions
            WHERE relationship_id IS NOT NULL
            GROUP BY relationship_type, relationship_id
        ),
        relationship_support_summary AS (
            SELECT
                relationship_type,
                max(support_rows)::bigint AS max_support_contributions_per_edge
            FROM relationship_support
            GROUP BY relationship_type
        )
        SELECT
            c.relationship_type,
            count(*)::bigint AS contributions,
            count(DISTINCT c.relationship_id)::bigint AS edges,
            count(*) FILTER (WHERE c.relationship_id IS NULL)::bigint AS unbound_contributions,
            (
                count(*) FILTER (WHERE c.relationship_id IS NOT NULL)
                - count(DISTINCT c.relationship_id)
            )::bigint AS reinforced_support_contributions,
            coalesce(max(s.max_support_contributions_per_edge), 0)::bigint
                AS max_support_contributions_per_edge,
            count(*) FILTER (
                WHERE {jsonb_locator_present_sql("c.evidence_locator")}
            )::bigint AS evidence_located,
            count(*) FILTER (
                WHERE nullif(trim(c.evidence_summary), '') IS NOT NULL
            )::bigint AS evidence_summarized
        FROM semantic_contributions c
        LEFT JOIN relationship_support_summary s
          ON s.relationship_type = c.relationship_type
        GROUP BY c.relationship_type
        ORDER BY contributions DESC, relationship_type ASC
        """,
            project,
            {
                "semantic_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
                "semantic_prefix": f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:%",
            },
        ),
    )
    opportunities = _timed(
        stage_timings,
        "source_defined_lift_opportunities",
        lambda: rows(
            session,
            f"""
        SELECT
            m.mapping_config->>'entity_type' AS fact_entity_type,
            count(*)::bigint AS active_mappings,
            sum(coalesce(latest.row_count, 0))::bigint AS latest_materialized_rows,
            max(coalesce(latest.relationship_count, 0))::bigint AS largest_relationship_count,
            max(
                jsonb_array_length(coalesce(m.mapping_config->'relationship_mappings', '[]'))
            )::bigint
                AS max_endpoint_relationship_mappings
        FROM tabular_ontology_mappings m
        LEFT JOIN LATERAL (
            SELECT r.row_count, r.relationship_count
            FROM tabular_ontology_materialization_runs r
            WHERE r.mapping_id = m.id
            ORDER BY r.started_at DESC NULLS LAST
            LIMIT 1
        ) latest ON true
        WHERE m.project_id = :project_id
          AND {tenant_predicate_sql("m")}
          AND m.status = 'active'
          AND jsonb_array_length(coalesce(m.mapping_config->'relationship_mappings', '[]')) >= 2
          AND jsonb_array_length(coalesce(m.mapping_config->'semantic_fact_lifts', '[]')) = 0
        GROUP BY m.mapping_config->>'entity_type'
        ORDER BY latest_materialized_rows DESC, active_mappings DESC
        LIMIT :limit
        """,
            project,
            {"limit": limit},
        ),
    )
    lift_configs = _timed(
        stage_timings,
        "configured_semantic_fact_lifts",
        lambda: rows(
            session,
            f"""
        SELECT
            m.mapping_config->>'entity_type' AS fact_entity_type,
            count(*)::bigint AS active_mappings,
            sum(jsonb_array_length(coalesce(m.mapping_config->'semantic_fact_lifts', '[]')))::bigint
                AS semantic_fact_lifts
        FROM tabular_ontology_mappings m
        WHERE m.project_id = :project_id
          AND {tenant_predicate_sql("m")}
          AND m.status = 'active'
          AND jsonb_array_length(coalesce(m.mapping_config->'semantic_fact_lifts', '[]')) > 0
        GROUP BY m.mapping_config->>'entity_type'
        ORDER BY semantic_fact_lifts DESC, active_mappings DESC
        """,
            project,
        ),
    )
    configured_without_outputs = _timed(
        stage_timings,
        "configured_semantic_fact_lifts_without_outputs",
        lambda: rows(
            session,
            f"""
        WITH configured_lifts AS (
            SELECT
                m.id,
                m.project_id,
                m.tenant_id,
                m.mapping_config,
                m.mapping_config->>'entity_type' AS fact_entity_type,
                coalesce(lift.value->>'key', '') AS semantic_lift_key,
                lift.value AS semantic_lift_config,
                coalesce(latest.row_count, 0)::bigint AS latest_materialized_rows,
                coalesce(outputs.contributions, 0)::bigint AS semantic_lift_contributions
            FROM tabular_ontology_mappings m
            JOIN LATERAL jsonb_array_elements(
                coalesce(m.mapping_config->'semantic_fact_lifts', '[]')
            ) AS lift(value) ON true
            LEFT JOIN LATERAL (
                SELECT r.row_count
                FROM tabular_ontology_materialization_runs r
                WHERE r.mapping_id = m.id
                  AND r.status = 'completed'
                ORDER BY r.started_at DESC NULLS LAST
                LIMIT 1
            ) latest ON true
            LEFT JOIN LATERAL (
                SELECT count(*)::bigint AS contributions
                FROM ontology_relationship_evidence c
                WHERE c.project_id = m.project_id
                  AND {tenant_predicate_sql("c")}
                  AND c.status = 'active'
                  AND c.projector_id = (
                      :semantic_key || ':' || m.id::text || ':' || (lift.value->>'key')
                  )
            ) outputs ON true
            WHERE m.project_id = :project_id
              AND {tenant_predicate_sql("m")}
              AND m.status = 'active'
              AND jsonb_array_length(coalesce(m.mapping_config->'semantic_fact_lifts', '[]')) > 0
              AND coalesce(lift.value->>'key', '') != ''
        ),
        missing_output_lifts AS (
            SELECT *
            FROM configured_lifts
            WHERE latest_materialized_rows > 0
              AND semantic_lift_contributions = 0
        )
        SELECT
            m.fact_entity_type,
            m.semantic_lift_key,
            count(*)::bigint AS active_mappings,
            sum(m.latest_materialized_rows)::bigint AS latest_materialized_rows,
            sum(coalesce(liftable.liftable_fact_rows, 0))::bigint AS liftable_fact_rows,
            count(*)::bigint AS configured_lifts,
            sum(m.semantic_lift_contributions)::bigint AS semantic_lift_contributions
        FROM missing_output_lifts m
        LEFT JOIN LATERAL (
            WITH lift_roles AS (
                SELECT
                    coalesce(m.semantic_lift_config->'endpoint_roles', '{{}}'::jsonb)
                        AS endpoint_roles
            )
            SELECT count(*)::bigint AS liftable_fact_rows
            FROM entity_tabular_contributions fact_contribution
            JOIN lift_roles
              ON EXISTS (
                  SELECT 1
                  FROM jsonb_each(lift_roles.endpoint_roles) AS role(key, value)
                  WHERE coalesce(role.value->>'relationship_type', '') != ''
              )
            WHERE fact_contribution.project_id = m.project_id
              AND {tenant_predicate_sql("fact_contribution")}
              AND fact_contribution.mapping_id = m.id
              AND fact_contribution.relationship_id IS NULL
              AND fact_contribution.entity_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM jsonb_each(lift_roles.endpoint_roles) AS required(key, value)
                  WHERE coalesce(required.value->>'relationship_type', '') != ''
                    AND NOT EXISTS (
                        SELECT 1
                        FROM entity_relationships edge
                        JOIN entities endpoint
                          ON endpoint.id = CASE
                              WHEN coalesce(required.value->>'direction', 'outgoing')
                                   = 'incoming'
                              THEN edge.from_entity_id
                              ELSE edge.to_entity_id
                          END
                         AND endpoint.project_id = m.project_id
                         AND {tenant_predicate_sql("endpoint")}
                         AND endpoint.archived_at IS NULL
                        WHERE edge.project_id = m.project_id
                          AND {tenant_predicate_sql("edge")}
                          AND edge.relationship_type = required.value->>'relationship_type'
                          AND (
                              (
                                  coalesce(required.value->>'direction', 'outgoing')
                                      = 'incoming'
                                  AND edge.to_entity_id = fact_contribution.entity_id
                              )
                              OR (
                                  coalesce(required.value->>'direction', 'outgoing')
                                      != 'incoming'
                                  AND edge.from_entity_id = fact_contribution.entity_id
                              )
                          )
                    )
              )
        ) liftable ON true
        WHERE coalesce(liftable.liftable_fact_rows, 0) > 0
        GROUP BY m.fact_entity_type, m.semantic_lift_key
        ORDER BY latest_materialized_rows DESC, active_mappings DESC
        LIMIT :limit
        """,
            project,
            {"semantic_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY, "limit": limit},
        ),
    )
    semantic_lift_payload = [
        _with_reinforced_support_aliases(row_dict(row)) for row in semantic_lift_counts
    ]
    lift_config_payload = [row_dict(row) for row in lift_configs]
    opportunity_payload = [row_dict(row) for row in opportunities]
    configured_without_outputs_payload = [row_dict(row) for row in configured_without_outputs]
    support_quality = _timed(
        stage_timings,
        "semantic_fact_lift_support_quality",
        lambda: semantic_fact_lift_support_quality(session, project, limit=limit),
    )
    summary = _timed(
        stage_timings,
        "semantic_fact_lift_summary",
        lambda: _semantic_fact_lift_summary(
            configured=lift_config_payload,
            contributions=semantic_lift_payload,
            missing_outputs=configured_without_outputs_payload,
            opportunities=opportunity_payload,
        ),
    )
    return {
        "deterministic_projector_keys": list(DETERMINISTIC_PROJECTOR_KEYS),
        "non_llm_relationship_contributions": [
            _with_reinforced_support_aliases(row_dict(row)) for row in non_llm_counts
        ],
        "semantic_fact_lift_contributions": semantic_lift_payload,
        "configured_semantic_fact_lifts": lift_config_payload,
        "configured_semantic_fact_lifts_without_outputs": configured_without_outputs_payload,
        "source_defined_lift_opportunities": opportunity_payload,
        "semantic_fact_lift_support_quality": support_quality,
        "semantic_fact_lift_summary": summary,
        "stage_timings_sec": stage_timings,
    }


def _non_llm_relationship_counts(
    session: Session,
    project: Project,
    *,
    limit: int,
    relationship_contribution_summary: list[dict[str, Any]] | None,
) -> list[Any]:
    summary_rows = _non_llm_counts_from_relationship_summary(
        relationship_contribution_summary,
        limit=limit,
    )
    if summary_rows is not None:
        return summary_rows
    return rows(
        session,
        f"""
        WITH deterministic_contributions AS (
            SELECT
                split_part(projector_id, ':', 1) AS projector_key,
                relationship_type,
                relationship_id
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.status = 'active'
              AND (
                c.projector_id = ANY(:deterministic_keys)
                OR c.projector_id LIKE ANY(:deterministic_prefixes)
              )
        )
        SELECT
            projector_key,
            relationship_type,
            count(*)::bigint AS contributions,
            count(DISTINCT relationship_id)::bigint AS edges,
            count(*) FILTER (WHERE relationship_id IS NULL)::bigint AS unbound_contributions,
            (
                count(*) FILTER (WHERE relationship_id IS NOT NULL)
                - count(DISTINCT relationship_id)
            )::bigint AS reinforced_support_contributions
        FROM deterministic_contributions
        GROUP BY projector_key, relationship_type
        ORDER BY contributions DESC, projector_key ASC, relationship_type ASC
        LIMIT :limit
        """,
        project,
        {
            "deterministic_keys": list(DETERMINISTIC_PROJECTOR_KEYS),
            "deterministic_prefixes": [
                f"{projector_key}:%" for projector_key in DETERMINISTIC_PROJECTOR_KEYS
            ],
            "limit": limit,
        },
    )


def _non_llm_counts_from_relationship_summary(
    relationship_contribution_summary: list[dict[str, Any]] | None,
    *,
    limit: int,
) -> list[dict[str, Any]] | None:
    if relationship_contribution_summary is None:
        return None
    if len(relationship_contribution_summary) >= limit:
        return None
    deterministic_keys = set(DETERMINISTIC_PROJECTOR_KEYS)
    rows_from_summary: list[dict[str, Any]] = []
    for row in relationship_contribution_summary:
        projector_key = str(row.get("projector_key") or "")
        if projector_key not in deterministic_keys:
            continue
        contributions = int(row.get("contributions") or 0)
        edges = int(row.get("supported_edges") or 0)
        unbound = int(row.get("unbound_contributions") or 0)
        rows_from_summary.append(
            _with_reinforced_support_aliases(
                {
                    "projector_key": projector_key,
                    "relationship_type": row.get("relationship_type"),
                    "contributions": contributions,
                    "edges": edges,
                    "unbound_contributions": unbound,
                    "reinforced_support_contributions": max(
                        contributions - unbound - edges,
                        0,
                    ),
                }
            )
        )
    rows_from_summary.sort(
        key=lambda row: (
            -int(row["contributions"]),
            str(row["projector_key"]),
            str(row["relationship_type"]),
        )
    )
    return rows_from_summary[:limit]


def _timed(stage_timings: dict[str, float], stage_name: str, operation: Any) -> Any:
    started_at = perf_counter()
    try:
        return operation()
    finally:
        stage_timings[stage_name] = round(perf_counter() - started_at, 6)


def _with_reinforced_support_aliases(row: dict[str, Any]) -> dict[str, Any]:
    reinforced_support = int(
        row.get("reinforced_support_contributions")
        or row.get("duplicate_support_contributions")
        or 0
    )
    row["reinforced_support_contributions"] = reinforced_support
    row["duplicate_support_contributions"] = reinforced_support
    return row


def _semantic_fact_lift_summary(
    *,
    configured: list[dict[str, Any]],
    contributions: list[dict[str, Any]],
    missing_outputs: list[dict[str, Any]],
    opportunities: list[dict[str, Any]],
) -> dict[str, Any]:
    total_contributions = sum(int(row.get("contributions") or 0) for row in contributions)
    total_edges = sum(int(row.get("edges") or 0) for row in contributions)
    evidence_located = sum(int(row.get("evidence_located") or 0) for row in contributions)
    evidence_summarized = sum(int(row.get("evidence_summarized") or 0) for row in contributions)
    reinforced_support = sum(
        int(
            row.get("reinforced_support_contributions")
            or row.get("duplicate_support_contributions")
            or 0
        )
        for row in contributions
    )
    supported_outputs = total_edges + reinforced_support
    unbound = sum(int(row.get("unbound_contributions") or 0) for row in contributions)
    summary = {
        "configured_active_mappings": sum(
            int(row.get("active_mappings") or 0) for row in configured
        ),
        "configured_lifts": sum(int(row.get("semantic_fact_lifts") or 0) for row in configured),
        "relationship_types": len(contributions),
        "contributions": total_contributions,
        "edges": total_edges,
        "reinforced_support_contributions": reinforced_support,
        "unbound_contributions": unbound,
        "evidence_located": evidence_located,
        "evidence_summarized": evidence_summarized,
        "missing_evidence_locators": max(total_contributions - evidence_located, 0),
        "missing_evidence_summaries": max(total_contributions - evidence_summarized, 0),
        "evidence_coverage_ratio": _ratio(evidence_located, total_contributions),
        "evidence_summary_coverage_ratio": _ratio(evidence_summarized, total_contributions),
        "edge_materialization_ratio": _ratio(supported_outputs, total_contributions),
        "distinct_edge_materialization_ratio": _ratio(total_edges, total_contributions),
        "configured_fact_types_without_outputs": len(missing_outputs),
        "source_defined_lift_opportunity_fact_types": len(opportunities),
        "source_defined_lift_opportunity_rows": sum(
            int(row.get("latest_materialized_rows") or 0) for row in opportunities
        ),
    }
    summary["duplicate_support_contributions"] = reinforced_support
    return summary


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 6)
