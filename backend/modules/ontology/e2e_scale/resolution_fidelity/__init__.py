"""Current-run resolution fidelity validation for ontology scale harnesses."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.sql.stages import (
    prepare_projection_membership_stage,
)
from backend.modules.ontology.e2e_scale.resolution_fidelity.hard_identifiers import (
    _hard_identifier_row,
)
from backend.modules.ontology.e2e_scale.resolution_fidelity.probabilistic import (
    _probabilistic_row,
)
from backend.modules.ontology.e2e_scale.resolution_fidelity.pseudonyms import _pseudonym_row
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)
from backend.modules.ontology.stress_fixture.sql import STRESS_AUTHOR


def resolution_fidelity_validation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    active_revision_id: uuid.UUID | None,
    fixture: dict[str, Any],
) -> dict[str, Any]:
    """Validate hard-identifier cluster fidelity for the current fixture batch."""

    batch_tag = str(fixture.get("batch_tag") or "")
    source_asset_kind = str(fixture.get("source_asset_kind") or "")
    source_asset_id = fixture.get("source_asset_id")
    if not batch_tag or not source_asset_kind or not source_asset_id:
        return {"enabled": False}

    params = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "batch_tag": batch_tag,
        "source_asset_kind": source_asset_kind,
        "source_asset_id": uuid.UUID(str(source_asset_id)),
    }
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
    session.execute(
        text(
            """
            DROP TABLE IF EXISTS ontology_e2e_resolution_fidelity_claims;
            CREATE TEMP TABLE ontology_e2e_resolution_fidelity_claims ON COMMIT DROP AS
            WITH raw_hard_contract_namespaces AS (
                SELECT
                    contract.entity_type_name,
                    namespace.value AS namespace_name
                FROM entity_resolution_contracts contract
                CROSS JOIN LATERAL jsonb_array_elements_text(
                    contract.hard_identifier_namespaces
                ) AS namespace(value)
                WHERE contract.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND contract.tenant_id IS NULL)
                    OR contract.tenant_id = :tenant_id
                  )
                  AND contract.enabled IS TRUE
                UNION ALL
                SELECT
                    contract.entity_type_name,
                    namespace.value->>'namespace' AS namespace_name
                FROM entity_resolution_contracts contract
                CROSS JOIN LATERAL jsonb_array_elements(
                    contract.identifier_role_config->'namespaces'
                ) AS namespace(value)
                WHERE contract.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND contract.tenant_id IS NULL)
                    OR contract.tenant_id = :tenant_id
                  )
                  AND contract.enabled IS TRUE
                  AND namespace.value->>'role' = 'entity_unique'
                  AND namespace.value->>'namespace' IS NOT NULL
            ),
            hard_contract_namespaces AS (
                SELECT DISTINCT entity_type_name, namespace_name
                FROM raw_hard_contract_namespaces
                WHERE namespace_name IS NOT NULL
            )
            SELECT
                claim.entity_type_name,
                claim.entity_id,
                claim.namespace_name,
                claim.normalized_value,
                COALESCE(membership.canonical_entity_id, claim.entity_id) AS canonical_id
            FROM entity_identifier_claims claim
            JOIN hard_contract_namespaces hard
              ON hard.entity_type_name = claim.entity_type_name
             AND hard.namespace_name = claim.namespace_name
            LEFT JOIN network_graph_projection_revision_memberships_stage membership
              ON membership.member_entity_id = claim.entity_id
            WHERE claim.project_id = :project_id
              AND (
                (:tenant_id IS NULL AND claim.tenant_id IS NULL)
                OR claim.tenant_id = :tenant_id
              )
              AND claim.source_asset_kind = :source_asset_kind
              AND claim.source_asset_id = :source_asset_id
              AND claim.metadata_json ? 'batch_tag'
              AND claim.metadata_json->>'batch_tag' = :batch_tag
              AND claim.revoked_at IS NULL
              AND claim.entity_id IS NOT NULL
              AND claim.normalized_value IS NOT NULL;
            """
        ),
        params,
    )
    session.execute(
        text(
            """
            CREATE INDEX ontology_e2e_fidelity_claim_group_idx
              ON ontology_e2e_resolution_fidelity_claims (
                entity_type_name,
                namespace_name,
                normalized_value
              );
            CREATE INDEX ontology_e2e_fidelity_claim_entity_idx
              ON ontology_e2e_resolution_fidelity_claims (entity_type_name, entity_id);
            CREATE INDEX ontology_e2e_fidelity_claim_canonical_idx
              ON ontology_e2e_resolution_fidelity_claims (
                entity_type_name,
                canonical_id,
                namespace_name
              );
            ANALYZE ontology_e2e_resolution_fidelity_claims;
            """
        )
    )
    hard_identifier_row = _hard_identifier_row(session)
    probabilistic_row = _probabilistic_row(session, params)
    pseudonym_row = _pseudonym_row(session, params)
    return {
        "enabled": True,
        "batch_tag": batch_tag,
        "source_asset_kind": source_asset_kind,
        "source_asset_id": str(source_asset_id),
        "hard_identifier_contracts": int(
            hard_identifier_row.hard_identifier_contracts or 0
        ),
        "hard_identifier_claims": int(hard_identifier_row.hard_identifier_claims or 0),
        "hard_identifier_groups": int(hard_identifier_row.hard_identifier_groups or 0),
        "split_hard_identifier_groups": int(
            hard_identifier_row.split_hard_identifier_groups or 0
        ),
        "split_hard_identifier_group_samples": list(
            hard_identifier_row.split_hard_identifier_group_samples or []
        ),
        "canonical_hard_identifier_conflicts": int(
            hard_identifier_row.canonical_hard_identifier_conflicts or 0
        ),
        "canonical_hard_identifier_conflict_samples": list(
            hard_identifier_row.canonical_hard_identifier_conflict_samples or []
        ),
        "probabilistic_entity_type": STRESS_PROBABILISTIC_ORGANIZATION,
        "probabilistic_entity_count": int(probabilistic_row.entity_count or 0),
        "probabilistic_source_groups": int(probabilistic_row.source_groups or 0),
        "probabilistic_auto_groups": int(probabilistic_row.auto_groups or 0),
        "probabilistic_review_groups": int(probabilistic_row.review_groups or 0),
        "split_probabilistic_auto_groups": int(
            probabilistic_row.split_auto_groups or 0
        ),
        "split_probabilistic_auto_group_samples": list(
            probabilistic_row.split_auto_group_samples or []
        ),
        "overmerged_probabilistic_review_groups": int(
            probabilistic_row.overmerged_review_groups or 0
        ),
        "overmerged_probabilistic_review_group_samples": list(
            probabilistic_row.overmerged_review_group_samples or []
        ),
        "cross_group_probabilistic_canonical_clusters": int(
            probabilistic_row.cross_group_canonical_clusters or 0
        ),
        "cross_group_probabilistic_canonical_cluster_samples": list(
            probabilistic_row.cross_group_canonical_cluster_samples or []
        ),
        "probabilistic_pseudonym_groups": int(probabilistic_row.pseudonym_groups or 0),
        "merged_probabilistic_pseudonym_groups": int(
            probabilistic_row.merged_pseudonym_groups or 0
        ),
        "merged_probabilistic_pseudonym_group_samples": list(
            probabilistic_row.merged_pseudonym_group_samples or []
        ),
        "pseudonym_author_entity_type": STRESS_AUTHOR,
        "pseudonym_author_groups": int(pseudonym_row.pseudonym_groups or 0),
        "unmerged_pseudonym_author_groups": int(
            pseudonym_row.unmerged_pseudonym_groups or 0
        ),
        "unmerged_pseudonym_author_group_samples": list(
            pseudonym_row.unmerged_pseudonym_group_samples or []
        ),
        "degenerate_name_pseudonym_author_groups": int(
            pseudonym_row.degenerate_name_pseudonym_groups or 0
        ),
    }


__all__ = ["resolution_fidelity_validation"]
