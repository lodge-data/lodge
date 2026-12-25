"""Diagnostics shared by ontology scale probe scripts and tests."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.types import (
    IDENTIFIER_ROLE_COMPOSITE_COMPONENT,
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_FORBIDDEN_AUTO_MERGE,
    IDENTIFIER_ROLE_GROUPING_KEY,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    entity_unique_composite_key_specs,
    identifier_roles_for_contract,
)


def with_identifier_resolution_risk(
    row: dict[str, Any],
    *,
    contract_lookup: dict[str, EntityResolutionContract],
    cannot_link_counts_by_type: dict[str, int] | None = None,
    composite_key_stats_by_type: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    entity_type = str(row["entity_type"])
    namespace = str(row["namespace"])
    contract = contract_lookup.get(entity_type)
    cannot_link_candidates = int((cannot_link_counts_by_type or {}).get(entity_type) or 0)
    cannot_link_duplicate_blocks = int(row.get("cannot_link_duplicate_blocks") or 0)
    if contract is None:
        return _risk_payload(
            row,
            contract_strategy=None,
            role=None,
            has_entity_unique_composite=False,
            source_defined=False,
            cannot_link_candidates=cannot_link_candidates,
            composite_key_stats=None,
            risk="uncontracted_duplicate_identifier",
        )

    roles = identifier_roles_for_contract(contract)
    role = roles.get(namespace)
    has_entity_unique_composite = bool(entity_unique_composite_key_specs(contract))
    if contract.strategy == "disabled":
        risk = "ignored_disabled_contract"
    elif role == IDENTIFIER_ROLE_ENTITY_UNIQUE:
        risk = (
            "cannot_link_conflict_block"
            if cannot_link_duplicate_blocks >= int(row.get("duplicate_blocks") or 0)
            else "entity_unique_duplicate_block"
        )
    elif role == IDENTIFIER_ROLE_WEAK_SIGNAL:
        risk = "weak_signal_block"
    elif role in {
        IDENTIFIER_ROLE_COMPOSITE_COMPONENT,
        IDENTIFIER_ROLE_GROUPING_KEY,
        IDENTIFIER_ROLE_FORBIDDEN_AUTO_MERGE,
    } or has_entity_unique_composite:
        risk = "contextual_or_composite_identifier"
    else:
        risk = "unconfigured_identifier_claim"
    return _risk_payload(
        row,
        contract_strategy=contract.strategy,
        role=role,
        has_entity_unique_composite=has_entity_unique_composite,
        source_defined=bool((contract.metadata_json or {}).get("source_defined")),
        cannot_link_candidates=cannot_link_candidates,
        composite_key_stats=(composite_key_stats_by_type or {}).get(entity_type),
        risk=risk,
    )


def duplicate_identifier_risk_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: dict[str, dict[str, int]] = {}
    for row in rows:
        risk = str(row["resolution_risk"])
        bucket = summary.setdefault(risk, {"duplicate_blocks": 0, "duplicate_entities": 0})
        bucket["duplicate_blocks"] += int(row.get("duplicate_blocks") or 0)
        bucket["duplicate_entities"] += int(row.get("duplicate_entities") or 0)
    return [
        {"resolution_risk": risk, **counts}
        for risk, counts in sorted(
            summary.items(),
            key=lambda item: (-item[1]["duplicate_entities"], item[0]),
        )
    ]


def duplicate_identifier_actionability_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for row in rows:
        risk = str(row["resolution_risk"])
        status = str(row.get("composite_key_status") or "not_applicable")
        key = f"{risk}:{status}"
        bucket = summary.setdefault(
            key,
            {
                "duplicate_blocks": 0,
                "duplicate_entities": 0,
                "resolution_risk": risk,
                "composite_key_status": status,
            },
        )
        bucket["duplicate_blocks"] += int(row.get("duplicate_blocks") or 0)
        bucket["duplicate_entities"] += int(row.get("duplicate_entities") or 0)
    return sorted(
        summary.values(),
        key=lambda item: (-item["duplicate_entities"], item["resolution_risk"]),
    )


def latest_cannot_link_counts_by_type(session: Session, project: Project) -> dict[str, int]:
    rows = session.execute(
        text(
            f"""
            WITH latest_runs AS (
                SELECT DISTINCT ON (r.entity_type_name)
                    r.entity_type_name,
                    r.counts
                FROM entity_resolution_runs r
                WHERE r.project_id = :project_id
                  AND {_tenant_predicate_sql("r")}
                  AND r.status = 'completed'
                ORDER BY r.entity_type_name, r.started_at DESC NULLS LAST, r.created_at DESC
            )
            SELECT
                entity_type_name,
                coalesce((counts->>'cannot_link')::bigint, 0)::bigint AS cannot_link
            FROM latest_runs
            """
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id},
    ).all()
    return {str(row.entity_type_name): int(row.cannot_link or 0) for row in rows}


def _risk_payload(
    row: dict[str, Any],
    *,
    contract_strategy: str | None,
    role: str | None,
    has_entity_unique_composite: bool,
    source_defined: bool,
    cannot_link_candidates: int,
    composite_key_stats: dict[str, dict[str, Any]] | None,
    risk: str,
) -> dict[str, Any]:
    composite_payload = _composite_key_payload(composite_key_stats)
    return {
        **row,
        "contract_strategy": contract_strategy,
        "identifier_role": role,
        "has_entity_unique_composite_key": has_entity_unique_composite,
        "source_defined_contract": source_defined,
        "latest_cannot_link_candidates": cannot_link_candidates,
        "cannot_link_duplicate_blocks": int(row.get("cannot_link_duplicate_blocks") or 0),
        "cannot_link_pairs": int(row.get("cannot_link_pairs") or 0),
        **composite_payload,
        "resolution_risk": risk,
    }


def _composite_key_payload(
    stats: dict[str, dict[str, Any]] | None,
) -> dict[str, Any]:
    if not stats:
        return {
            "composite_key_status": None,
            "composite_key_count": 0,
            "composite_key_max_coverage_ratio": 0.0,
            "composite_key_candidate_pairs": 0,
            "composite_key_duplicate_blocks": 0,
            "composite_key_largest_duplicate_block": 0,
        }

    values = [dict(item or {}) for item in stats.values()]
    max_coverage = max(float(item.get("coverage_ratio") or 0.0) for item in values)
    candidate_pairs = sum(int(item.get("candidate_pairs") or 0) for item in values)
    duplicate_blocks = sum(int(item.get("duplicate_blocks") or 0) for item in values)
    largest_duplicate_block = max(int(item.get("largest_duplicate_block") or 0) for item in values)
    has_complete_clean_key = any(
        float(item.get("coverage_ratio") or 0.0) >= 0.999999
        and int(item.get("candidate_pairs") or 0) == 0
        for item in values
    )
    has_partial_clean_key = any(
        float(item.get("coverage_ratio") or 0.0) > 0.0
        and int(item.get("candidate_pairs") or 0) == 0
        for item in values
    )
    if candidate_pairs > 0:
        status = "composite_key_duplicates_remaining"
    elif has_complete_clean_key:
        status = "covered_by_unique_composite_key"
    elif has_partial_clean_key:
        status = "partial_unique_composite_key_coverage"
    else:
        status = "composite_key_incomplete_coverage"
    return {
        "composite_key_status": status,
        "composite_key_count": len(values),
        "composite_key_max_coverage_ratio": round(max_coverage, 6),
        "composite_key_candidate_pairs": candidate_pairs,
        "composite_key_duplicate_blocks": duplicate_blocks,
        "composite_key_largest_duplicate_block": largest_duplicate_block,
    }


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


__all__ = [
    "duplicate_identifier_actionability_summary",
    "duplicate_identifier_risk_summary",
    "latest_cannot_link_counts_by_type",
    "with_identifier_resolution_risk",
]
