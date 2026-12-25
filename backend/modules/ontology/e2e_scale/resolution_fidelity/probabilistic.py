"""Probabilistic organization group fidelity aggregation for the resolution fidelity gate."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)


def _probabilistic_row(session: Session, params: dict[str, Any]) -> Any:
    return session.execute(
        text(
            """
            WITH fixture_entities AS (
                SELECT
                    e.id,
                    (
                        CASE
                            WHEN e.properties->>'group_index' ~ '^[0-9]+$'
                            THEN (e.properties->>'group_index')::bigint
                        END
                    ) AS group_index,
                    COALESCE(
                        (e.properties->>'probabilistic_review_group')::boolean,
                        false
                    ) AS review_group,
                    COALESCE(
                        (e.properties->>'probabilistic_pseudonym_group')::boolean,
                        false
                    ) AS pseudonym_group,
                    COALESCE(membership.canonical_entity_id, e.id) AS canonical_id
                FROM entities e
                LEFT JOIN network_graph_projection_revision_memberships_stage membership
                  ON membership.member_entity_id = e.id
                WHERE e.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND e.tenant_id IS NULL)
                    OR e.tenant_id = :tenant_id
                  )
                  AND e.source_asset_kind = :source_asset_kind
                  AND e.source_asset_id = :source_asset_id
                  AND e.entity_type = :probabilistic_entity_type
                  AND e.properties::jsonb ? 'batch_tag'
                  AND e.properties->>'batch_tag' = :batch_tag
            ),
            valid_entities AS (
                SELECT *
                FROM fixture_entities
                WHERE group_index IS NOT NULL
            ),
            source_groups AS (
                SELECT
                    group_index,
                    bool_or(review_group) AS review_group,
                    bool_or(pseudonym_group) AS pseudonym_group,
                    count(DISTINCT id)::bigint AS entity_count,
                    count(DISTINCT canonical_id)::bigint AS canonical_count
                FROM valid_entities
                GROUP BY group_index
            ),
            split_auto_groups AS (
                SELECT *
                FROM source_groups
                WHERE NOT review_group
                  AND NOT pseudonym_group
                  AND entity_count > 1
                  AND canonical_count > 1
            ),
            overmerged_review_groups AS (
                SELECT *
                FROM source_groups
                WHERE review_group
                  AND canonical_count < entity_count
            ),
            merged_pseudonym_groups AS (
                SELECT *
                FROM source_groups
                WHERE pseudonym_group
                  AND canonical_count < entity_count
            ),
            cross_group_clusters AS (
                SELECT
                    canonical_id,
                    count(DISTINCT group_index)::bigint AS group_count,
                    count(DISTINCT id)::bigint AS entity_count
                FROM valid_entities
                GROUP BY canonical_id
                HAVING count(DISTINCT group_index) > 1
            )
            SELECT
                (SELECT count(*)::bigint FROM valid_entities) AS entity_count,
                (SELECT count(*)::bigint FROM source_groups) AS source_groups,
                (
                    SELECT count(*)::bigint
                    FROM source_groups
                    WHERE review_group
                ) AS review_groups,
                (
                    SELECT count(*)::bigint
                    FROM source_groups
                    WHERE pseudonym_group
                ) AS pseudonym_groups,
                (
                    SELECT count(*)::bigint
                    FROM source_groups
                    WHERE NOT review_group
                      AND NOT pseudonym_group
                ) AS auto_groups,
                (
                    SELECT count(*)::bigint
                    FROM split_auto_groups
                ) AS split_auto_groups,
                (
                    SELECT count(*)::bigint
                    FROM overmerged_review_groups
                ) AS overmerged_review_groups,
                (
                    SELECT count(*)::bigint
                    FROM merged_pseudonym_groups
                ) AS merged_pseudonym_groups,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            group_index,
                            entity_count,
                            canonical_count
                        FROM merged_pseudonym_groups
                        ORDER BY group_index
                        LIMIT 10
                    ) sample_row
                ) AS merged_pseudonym_group_samples,
                (
                    SELECT count(*)::bigint
                    FROM cross_group_clusters
                ) AS cross_group_canonical_clusters,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            group_index,
                            entity_count,
                            canonical_count
                        FROM split_auto_groups
                        ORDER BY group_index
                        LIMIT 10
                    ) sample_row
                ) AS split_auto_group_samples,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            group_index,
                            entity_count,
                            canonical_count
                        FROM overmerged_review_groups
                        ORDER BY group_index
                        LIMIT 10
                    ) sample_row
                ) AS overmerged_review_group_samples,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            canonical_id::text AS canonical_id,
                            group_count,
                            entity_count
                        FROM cross_group_clusters
                        ORDER BY group_count DESC, entity_count DESC, canonical_id
                        LIMIT 10
                    ) sample_row
                ) AS cross_group_canonical_cluster_samples
            """
        ),
        {**params, "probabilistic_entity_type": STRESS_PROBABILISTIC_ORGANIZATION},
    ).one()


__all__ = ["_probabilistic_row"]
