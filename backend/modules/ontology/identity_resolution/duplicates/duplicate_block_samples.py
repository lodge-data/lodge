"""Bounded evidence samples for protected duplicate identifier blocks."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import base_params, tenant_predicate_sql
from backend.modules.ontology.identity_resolution.claims.claim_review_actions import (
    claim_review_actions,
)

CANNOT_LINK_CONFLICT_SAMPLE_LIMIT = 3
CLAIM_SAMPLE_LIMIT = 3


def cannot_link_conflict_samples_by_group(
    session: Session,
    project: Project,
    *,
    rows: Sequence[Any],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    groups = {(str(row[0]), str(row[1])) for row in rows if int(row[5] or 0) > 0}
    samples: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for namespace, entity_type in sorted(groups):
        block_rows = _cannot_link_covered_block_rows(
            session,
            project,
            namespace=namespace,
            entity_type=entity_type,
        )
        samples[(namespace, entity_type)] = [
            _cannot_link_conflict_sample(
                session,
                project,
                namespace=namespace,
                entity_type=entity_type,
                normalized_value=str(block.normalized_value),
                entity_count=int(block.entity_count or 0),
                pair_count=int(block.pair_count or 0),
                covered_pair_count=int(block.covered_pair_count or 0),
            )
            for block in block_rows
        ]
    return samples


def _cannot_link_covered_block_rows(
    session: Session,
    project: Project,
    *,
    namespace: str,
    entity_type: str,
) -> Sequence[Any]:
    return session.execute(
        text(
            f"""
            WITH claim_entities AS (
                SELECT
                    c.normalized_value,
                    count(DISTINCT c.entity_id)::bigint AS entity_count,
                    (
                        count(DISTINCT c.entity_id)::bigint
                        * (count(DISTINCT c.entity_id)::bigint - 1)
                        / 2
                    ) AS pair_count
                FROM entity_identifier_claims c
                JOIN entities e ON e.id = c.entity_id
                WHERE c.project_id = :project_id
                  AND {tenant_predicate_sql("c")}
                  AND e.project_id = c.project_id
                  AND (
                    (e.tenant_id IS NULL AND c.tenant_id IS NULL)
                    OR e.tenant_id = c.tenant_id
                  )
                  AND c.revoked_at IS NULL
                  AND e.archived_at IS NULL
                  AND c.entity_id IS NOT NULL
                  AND c.namespace_name = :namespace
                  AND c.entity_type_name = :entity_type
                GROUP BY c.normalized_value
                HAVING count(DISTINCT c.entity_id) > 1
            ),
            cannot_link_block_pairs AS (
                -- Claims carry the concrete block type; decisions from the
                -- wildcard contract are stamped '*', so the claim joins scope
                -- on the audited block type rather than the decision stamp.
                SELECT
                    d.evidence_value AS normalized_value,
                    count(DISTINCT d.pair_key)::bigint AS covered_pair_count
                FROM entity_resolution_decisions d
                JOIN entity_identifier_claims left_claim
                  ON left_claim.project_id = :project_id
                 AND {tenant_predicate_sql("left_claim")}
                 AND left_claim.entity_id = d.source_entity_id
                 AND left_claim.entity_type_name = :entity_type
                 AND left_claim.namespace_name = d.evidence_label
                 AND left_claim.normalized_value = d.evidence_value
                 AND left_claim.revoked_at IS NULL
                JOIN entity_identifier_claims right_claim
                  ON right_claim.project_id = :project_id
                 AND {tenant_predicate_sql("right_claim")}
                 AND right_claim.entity_id = d.candidate_entity_id
                 AND right_claim.entity_type_name = :entity_type
                 AND right_claim.namespace_name = d.evidence_label
                 AND right_claim.normalized_value = d.evidence_value
                 AND right_claim.revoked_at IS NULL
                JOIN entities left_entity
                  ON left_entity.id = d.source_entity_id
                 AND left_entity.project_id = :project_id
                 AND {tenant_predicate_sql("left_entity")}
                 AND left_entity.archived_at IS NULL
                JOIN entities right_entity
                  ON right_entity.id = d.candidate_entity_id
                 AND right_entity.project_id = :project_id
                 AND {tenant_predicate_sql("right_entity")}
                 AND right_entity.archived_at IS NULL
                WHERE d.project_id = :project_id
                  AND {tenant_predicate_sql("d")}
                  AND (d.entity_type_name = :entity_type OR d.entity_type_name = '*')
                  AND d.evidence_label = :namespace
                  AND d.status = 'rejected'
                  AND d.protected IS TRUE
                  AND d.source_kind IN ('hard_identifier_conflict_block', 'cannot_link')
                GROUP BY d.evidence_value
            )
            SELECT
                block.normalized_value,
                block.entity_count,
                block.pair_count,
                covered.covered_pair_count
            FROM claim_entities block
            JOIN cannot_link_block_pairs covered
              ON covered.normalized_value = block.normalized_value
            WHERE block.pair_count > 0
              AND covered.covered_pair_count >= block.pair_count
            ORDER BY block.entity_count DESC, block.normalized_value
            LIMIT :sample_limit
            """
        ),
        {
            **base_params(project),
            "namespace": namespace,
            "entity_type": entity_type,
            "sample_limit": CANNOT_LINK_CONFLICT_SAMPLE_LIMIT,
        },
    ).all()


def _cannot_link_conflict_sample(
    session: Session,
    project: Project,
    *,
    namespace: str,
    entity_type: str,
    normalized_value: str,
    entity_count: int,
    pair_count: int,
    covered_pair_count: int,
) -> dict[str, Any]:
    entities = _block_entities(
        session,
        project,
        namespace=namespace,
        entity_type=entity_type,
        normalized_value=normalized_value,
    )
    entity_ids = [entity["entity_id"] for entity in entities if entity["entity_id"] is not None]
    claim_rows = _block_identifier_claims(session, project, entity_ids=entity_ids)
    decisions = _block_cannot_link_decisions(
        session,
        project,
        namespace=namespace,
        entity_type=entity_type,
        normalized_value=normalized_value,
        entity_ids=entity_ids,
    )
    return {
        "namespace": namespace,
        "entity_type": entity_type,
        "normalized_value": normalized_value,
        "entity_count": entity_count,
        "pair_count": pair_count,
        "covered_pair_count": covered_pair_count,
        "claim_sample_limit": CLAIM_SAMPLE_LIMIT,
        "entities": entities,
        "duplicate_identifier_claims": _duplicate_identifier_claim_samples(
            claim_rows,
            namespace=namespace,
            normalized_value=normalized_value,
        ),
        "conflicting_identifier_namespaces": _conflicting_identifier_namespaces(
            claim_rows,
        ),
        "claim_review_actions": claim_review_actions(
            claim_rows,
            duplicate_namespace=namespace,
            duplicate_value=normalized_value,
            claim_samples=_claim_samples,
        ),
        "protected_decisions": decisions,
    }


def _block_entities(
    session: Session,
    project: Project,
    *,
    namespace: str,
    entity_type: str,
    normalized_value: str,
) -> list[dict[str, str | None]]:
    rows = (
        session.execute(
            text(
                f"""
            SELECT DISTINCT
                e.id::text AS entity_id,
                e.canonical_name
            FROM entity_identifier_claims c
            JOIN entities e ON e.id = c.entity_id
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND e.project_id = c.project_id
              AND (
                (e.tenant_id IS NULL AND c.tenant_id IS NULL)
                OR e.tenant_id = c.tenant_id
              )
              AND c.revoked_at IS NULL
              AND e.archived_at IS NULL
              AND c.entity_id IS NOT NULL
              AND c.namespace_name = :namespace
              AND c.entity_type_name = :entity_type
              AND c.normalized_value = :normalized_value
            ORDER BY e.canonical_name, e.id::text
            """
            ),
            {
                **base_params(project),
                "namespace": namespace,
                "entity_type": entity_type,
                "normalized_value": normalized_value,
            },
        )
        .mappings()
        .all()
    )
    return [
        {
            "entity_id": str(row["entity_id"]),
            "canonical_name": row["canonical_name"],
        }
        for row in rows
    ]


def _block_identifier_claims(
    session: Session,
    project: Project,
    *,
    entity_ids: Sequence[str],
) -> list[dict[str, Any]]:
    if not entity_ids:
        return []
    rows = (
        session.execute(
            text(
                f"""
            WITH ranked_claims AS (
                SELECT
                    c.id,
                    c.entity_id,
                    e.canonical_name,
                    c.namespace_name,
                    c.normalized_value,
                    c.source_asset_kind,
                    c.source_asset_id,
                    c.source_locator,
                    c.confidence,
                    c.validation_status,
                    c.metadata_json,
                    row_number() OVER (
                        PARTITION BY c.namespace_name, c.normalized_value
                        ORDER BY e.canonical_name, c.entity_id, c.id
                    ) AS claim_rank
                FROM entity_identifier_claims c
                JOIN entities e
                  ON e.id = c.entity_id
                 AND e.project_id = c.project_id
                 AND (
                    (e.tenant_id IS NULL AND c.tenant_id IS NULL)
                    OR e.tenant_id = c.tenant_id
                 )
                WHERE c.project_id = :project_id
                  AND {tenant_predicate_sql("c")}
                  AND c.revoked_at IS NULL
                  AND c.entity_id::text = ANY(:entity_ids)
            )
            SELECT
                c.namespace_name,
                c.normalized_value,
                count(DISTINCT c.entity_id)::bigint AS entity_count,
                count(*)::bigint AS claim_count,
                array_agg(DISTINCT c.entity_id::text ORDER BY c.entity_id::text) AS entity_ids,
                array_agg(DISTINCT c.source_asset_kind ORDER BY c.source_asset_kind)
                    FILTER (WHERE c.source_asset_kind IS NOT NULL) AS source_asset_kinds,
                jsonb_agg(
                    jsonb_build_object(
                        'claim_id', c.id::text,
                        'entity_id', c.entity_id::text,
                        'canonical_name', c.canonical_name,
                        'source_asset_kind', c.source_asset_kind,
                        'source_asset_id', c.source_asset_id::text,
                        'source_locator', c.source_locator,
                        'confidence', c.confidence,
                        'validation_status', c.validation_status,
                        'metadata', jsonb_strip_nulls(jsonb_build_object(
                            'source', c.metadata_json -> 'source',
                            'source_path', c.metadata_json -> 'source_path',
                            'source_column', c.metadata_json -> 'source_column',
                            'mapping_id', c.metadata_json -> 'mapping_id',
                            'fact_mapping_id', c.metadata_json -> 'fact_mapping_id',
                            'tabular_contribution_id',
                                c.metadata_json -> 'tabular_contribution_id',
                            'fact_contribution_id',
                                c.metadata_json -> 'fact_contribution_id',
                            'work_column', c.metadata_json -> 'work_column',
                            'target_id_column', c.metadata_json -> 'target_id_column',
                            'target_name_column', c.metadata_json -> 'target_name_column'
                        ))
                    )
                    ORDER BY c.canonical_name, c.entity_id, c.id
                ) FILTER (WHERE c.claim_rank <= :claim_sample_limit) AS claim_samples
            FROM ranked_claims c
            GROUP BY c.namespace_name, c.normalized_value
            ORDER BY c.namespace_name, c.normalized_value
            """
            ),
            {
                **base_params(project),
                "entity_ids": list(entity_ids),
                "claim_sample_limit": CLAIM_SAMPLE_LIMIT,
            },
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def _duplicate_identifier_claim_samples(
    claim_rows: Sequence[dict[str, Any]],
    *,
    namespace: str,
    normalized_value: str,
) -> list[dict[str, Any]]:
    for row in claim_rows:
        if (
            str(row["namespace_name"]) == namespace
            and str(row["normalized_value"]) == normalized_value
        ):
            return _claim_samples(row)
    return []


def _conflicting_identifier_namespaces(
    claim_rows: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_namespace: dict[str, list[dict[str, Any]]] = {}
    for row in claim_rows:
        by_namespace.setdefault(str(row["namespace_name"]), []).append(row)
    conflicts: list[dict[str, Any]] = []
    for namespace, rows in sorted(by_namespace.items()):
        if len(rows) <= 1:
            continue
        conflicts.append(
            {
                "namespace": namespace,
                "values": [
                    {
                        "normalized_value": str(row["normalized_value"]),
                        "entity_count": int(row["entity_count"] or 0),
                        "claim_count": int(row["claim_count"] or 0),
                        "entity_ids": [str(item) for item in row["entity_ids"] or []],
                        "source_asset_kinds": [
                            str(item) for item in row["source_asset_kinds"] or []
                        ],
                        "claim_samples": _claim_samples(row),
                    }
                    for row in rows
                ],
            }
        )
    return conflicts


def _claim_samples(row: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "claim_id": str(item.get("claim_id")),
            "entity_id": str(item.get("entity_id")),
            "canonical_name": item.get("canonical_name"),
            "source_asset_kind": item.get("source_asset_kind"),
            "source_asset_id": item.get("source_asset_id"),
            "source_locator": item.get("source_locator"),
            "confidence": item.get("confidence"),
            "validation_status": item.get("validation_status"),
            "metadata": item.get("metadata") or {},
        }
        for item in row.get("claim_samples") or []
    ]


def _block_cannot_link_decisions(
    session: Session,
    project: Project,
    *,
    namespace: str,
    entity_type: str,
    normalized_value: str,
    entity_ids: Sequence[str],
) -> list[dict[str, str | bool | None]]:
    if not entity_ids:
        return []
    rows = (
        session.execute(
            text(
                f"""
            SELECT
                d.id::text AS decision_id,
                d.source_entity_id::text AS source_entity_id,
                d.candidate_entity_id::text AS candidate_entity_id,
                d.source_kind,
                d.evidence_label,
                d.evidence_value,
                d.protected,
                d.decision_note
            FROM entity_resolution_decisions d
            WHERE d.project_id = :project_id
              AND {tenant_predicate_sql("d")}
              AND (d.entity_type_name = :entity_type OR d.entity_type_name = '*')
              AND d.evidence_label = :namespace
              AND d.evidence_value = :normalized_value
              AND d.status = 'rejected'
              AND d.protected IS TRUE
              AND d.source_kind IN ('hard_identifier_conflict_block', 'cannot_link')
              AND d.source_entity_id::text = ANY(:entity_ids)
              AND d.candidate_entity_id::text = ANY(:entity_ids)
            ORDER BY d.pair_key
            """
            ),
            {
                **base_params(project),
                "namespace": namespace,
                "entity_type": entity_type,
                "normalized_value": normalized_value,
                "entity_ids": list(entity_ids),
            },
        )
        .mappings()
        .all()
    )
    return [
        {
            "decision_id": str(row["decision_id"]),
            "source_entity_id": str(row["source_entity_id"]),
            "candidate_entity_id": str(row["candidate_entity_id"]),
            "source_kind": row["source_kind"],
            "evidence_label": row["evidence_label"],
            "evidence_value": row["evidence_value"],
            "protected": bool(row["protected"]),
            "decision_note": row["decision_note"],
        }
        for row in rows
    ]


__all__ = ["cannot_link_conflict_samples_by_group"]
