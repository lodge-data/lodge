"""Asset-boundary lane validation for ontology scale harnesses."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.sql.stages import (
    prepare_projection_membership_stage,
)
from backend.modules.ontology.stress_fixture.asset_boundary import STRESS_ASSET_PERSON


def asset_boundary_scope_validation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    active_revision_id: uuid.UUID | None,
    fixture: dict[str, Any],
    sample_limit: int = 10,
) -> dict[str, Any]:
    """Validate real-path projection counts and merge recall for the lane.

    Activation archives merged members, so the rollup deliberately includes
    archived rows: the lane asserts every projected row reached one canonical
    entity, not how many survivors remain active.
    """

    lane = dict(fixture.get("asset_boundary") or {})
    if not lane.get("enabled"):
        return {"enabled": False}
    datatable_id = uuid.UUID(str(lane["datatable_id"]))
    person_groups = int(lane["person_groups"])
    person_duplicates = int(lane["person_duplicates"])
    pseudonym_groups = int(lane["pseudonym_groups"])
    prepare_projection_membership_stage(session, active_revision_id)
    session.execute(
        text(
            """
            CREATE TEMP TABLE IF NOT EXISTS network_graph_projection_revision_memberships_stage (
              canonical_entity_id uuid,
              member_entity_id uuid
            ) ON COMMIT DROP
            """
        )
    )

    row = session.execute(
        text(
            """
            WITH lane_entities AS (
                SELECT
                    e.id,
                    e.canonical_name,
                    e.source_asset_kind,
                    (
                        CASE
                            WHEN e.properties->>'person_group' ~ '^[0-9]+(\\.0)?$'
                            THEN floor((e.properties->>'person_group')::numeric)::bigint
                        END
                    ) AS person_group,
                    COALESCE(
                        (e.properties->>'pseudonym_group')::boolean,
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
                  AND e.entity_type = :entity_type
                  AND e.source_asset_id = :datatable_id
            ),
            person_group_rollup AS (
                SELECT
                    person_group,
                    bool_or(pseudonym_group) AS pseudonym_group,
                    count(DISTINCT id)::bigint AS entity_count,
                    count(DISTINCT canonical_id)::bigint AS canonical_count,
                    count(DISTINCT canonical_name)::bigint AS distinct_name_count
                FROM lane_entities
                WHERE person_group IS NOT NULL
                GROUP BY person_group
            ),
            unmerged_groups AS (
                SELECT * FROM person_group_rollup WHERE canonical_count > 1
            ),
            claim_counts AS (
                SELECT count(*)::bigint AS value
                FROM entity_identifier_claims claim
                JOIN lane_entities lane_entity ON lane_entity.id = claim.entity_id
                WHERE claim.namespace_name = 'orcid'
                  AND claim.revoked_at IS NULL
            )
            SELECT
                (SELECT count(*)::bigint FROM lane_entities) AS entity_count,
                (
                    SELECT count(*)::bigint
                    FROM lane_entities
                    WHERE source_asset_kind <> 'datatable'
                ) AS non_datatable_entities,
                (SELECT count(*)::bigint FROM person_group_rollup) AS person_groups,
                (
                    SELECT count(*)::bigint
                    FROM person_group_rollup
                    WHERE pseudonym_group
                ) AS pseudonym_groups,
                (SELECT count(*)::bigint FROM unmerged_groups) AS unmerged_groups,
                (
                    SELECT count(*)::bigint
                    FROM unmerged_groups
                    WHERE pseudonym_group
                ) AS unmerged_pseudonym_groups,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT person_group, entity_count, canonical_count
                        FROM unmerged_groups
                        ORDER BY person_group
                        LIMIT :sample_limit
                    ) sample_row
                ) AS unmerged_group_samples,
                (
                    SELECT count(*)::bigint
                    FROM person_group_rollup
                    WHERE pseudonym_group
                      AND distinct_name_count < entity_count
                ) AS degenerate_name_pseudonym_groups,
                (SELECT value FROM claim_counts) AS identifier_claims
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": STRESS_ASSET_PERSON,
            "datatable_id": datatable_id,
            "sample_limit": max(1, int(sample_limit)),
        },
    ).one()
    return {
        "enabled": True,
        "entity_type": STRESS_ASSET_PERSON,
        "datatable_id": str(datatable_id),
        "expected_entities": person_groups * person_duplicates,
        "expected_person_groups": person_groups,
        "expected_pseudonym_groups": pseudonym_groups,
        "entity_count": int(row.entity_count or 0),
        "non_datatable_entities": int(row.non_datatable_entities or 0),
        "person_groups": int(row.person_groups or 0),
        "pseudonym_groups": int(row.pseudonym_groups or 0),
        "unmerged_groups": int(row.unmerged_groups or 0),
        "unmerged_group_samples": list(row.unmerged_group_samples or []),
        "unmerged_pseudonym_groups": int(row.unmerged_pseudonym_groups or 0),
        "degenerate_name_pseudonym_groups": int(
            row.degenerate_name_pseudonym_groups or 0
        ),
        "identifier_claims": int(row.identifier_claims or 0),
    }


def asset_boundary_scope_failures(validation: dict[str, Any]) -> list[str]:
    if not validation.get("enabled"):
        return []
    failures: list[str] = []
    entity_count = int(validation.get("entity_count") or 0)
    expected_entities = int(validation.get("expected_entities") or 0)
    if entity_count != expected_entities:
        failures.append(
            "asset-boundary lane projected "
            f"{entity_count} entities through the real tabular path; "
            f"expected {expected_entities}"
        )
    if int(validation.get("non_datatable_entities") or 0):
        failures.append(
            "asset-boundary lane has "
            f"{validation['non_datatable_entities']} entity(ies) whose "
            "source_asset_kind is not 'datatable'; the lane must use the real "
            "asset projection path"
        )
    person_groups = int(validation.get("person_groups") or 0)
    expected_groups = int(validation.get("expected_person_groups") or 0)
    if person_groups != expected_groups:
        failures.append(
            "asset-boundary lane rolled up "
            f"{person_groups} person group(s); expected {expected_groups}"
        )
    pseudonym_groups = int(validation.get("pseudonym_groups") or 0)
    expected_pseudonyms = int(validation.get("expected_pseudonym_groups") or 0)
    if pseudonym_groups != expected_pseudonyms:
        failures.append(
            "asset-boundary lane marked "
            f"{pseudonym_groups} pseudonym group(s); expected {expected_pseudonyms}"
        )
    if int(validation.get("unmerged_groups") or 0):
        failures.append(
            "asset-boundary lane has "
            f"{validation['unmerged_groups']} unmerged person group(s); "
            "hard-identifier resolution must merge every duplicate group "
            "projected through the real asset path"
        )
    if int(validation.get("unmerged_pseudonym_groups") or 0):
        failures.append(
            "asset-boundary lane has "
            f"{validation['unmerged_pseudonym_groups']} unmerged pseudonym "
            "group(s); cross-name recall through the real asset path must "
            "merge every pseudonym group"
        )
    if int(validation.get("degenerate_name_pseudonym_groups") or 0):
        failures.append(
            "asset-boundary lane has "
            f"{validation['degenerate_name_pseudonym_groups']} pseudonym group(s) "
            "without fully distinct member names; the lane fixture shape regressed"
        )
    identifier_claims = int(validation.get("identifier_claims") or 0)
    if identifier_claims != expected_entities:
        failures.append(
            "asset-boundary lane has "
            f"{identifier_claims} source-defined identifier claim(s); "
            f"expected {expected_entities} (one per projected row)"
        )
    return failures


__all__ = ["asset_boundary_scope_failures", "asset_boundary_scope_validation"]
