"""Pseudonym-group author fidelity aggregation for the resolution fidelity gate."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.stress_fixture.sql import STRESS_AUTHOR


def _pseudonym_row(session: Session, params: dict[str, Any]) -> Any:
    return session.execute(
        text(
            """
            WITH pseudonym_entities AS (
                SELECT
                    e.id,
                    (
                        CASE
                            WHEN e.properties->>'group_index' ~ '^[0-9]+$'
                            THEN (e.properties->>'group_index')::bigint
                        END
                    ) AS group_index,
                    e.canonical_name,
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
                  AND e.entity_type = :author_entity_type
                  AND (e.properties->>'pseudonym_group')::boolean IS TRUE
                  AND e.properties::jsonb ? 'batch_tag'
                  AND e.properties->>'batch_tag' = :batch_tag
            ),
            pseudonym_groups AS (
                SELECT
                    group_index,
                    count(DISTINCT id)::bigint AS entity_count,
                    count(DISTINCT canonical_id)::bigint AS canonical_count,
                    count(DISTINCT canonical_name)::bigint AS distinct_name_count
                FROM pseudonym_entities
                WHERE group_index IS NOT NULL
                GROUP BY group_index
            ),
            unmerged_groups AS (
                SELECT *
                FROM pseudonym_groups
                WHERE canonical_count > 1
            ),
            degenerate_name_groups AS (
                SELECT *
                FROM pseudonym_groups
                WHERE distinct_name_count < entity_count
            )
            SELECT
                (SELECT count(*)::bigint FROM pseudonym_groups) AS pseudonym_groups,
                (SELECT count(*)::bigint FROM unmerged_groups) AS unmerged_pseudonym_groups,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            group_index,
                            entity_count,
                            canonical_count,
                            distinct_name_count
                        FROM unmerged_groups
                        ORDER BY group_index
                        LIMIT 10
                    ) sample_row
                ) AS unmerged_pseudonym_group_samples,
                (
                    SELECT count(*)::bigint
                    FROM degenerate_name_groups
                ) AS degenerate_name_pseudonym_groups
            """
        ),
        {**params, "author_entity_type": STRESS_AUTHOR},
    ).one()


__all__ = ["_pseudonym_row"]
