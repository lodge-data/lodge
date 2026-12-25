"""Document-authority rollups for identity-resolution accuracy summaries."""

from __future__ import annotations

from typing import Any

SOURCE_CONTEXT_GAP_KEYS = (
    "no_source_context_spec_entities",
    "no_source_fact_row_entities",
    "source_name_mismatch_entities",
    "unique_source_context_match_entities",
    "ambiguous_source_context_match_entities",
    "invalid_source_context_identifier_entities",
    "unknown_source_context_entities",
)


def document_authority_gap_rollup(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: list[dict[str, Any]] = []
    for row in rows:
        item = _row_payload(row)
        if item is not None:
            by_type.append(item)
    by_type.sort(
        key=lambda item: (-int(item["total_missing_document_entities"]), item["entity_type"])
    )
    return {
        "types": len(by_type),
        "total_missing_document_entities": _sum_int(
            by_type,
            "total_missing_document_entities",
        ),
        "sampled_document_entities": _sum_int(by_type, "sampled_document_entities"),
        "entities_without_local_authority_candidates": _sum_int(
            by_type,
            "entities_without_local_authority_candidates",
        ),
        "ambiguous_local_authority_candidate_entities": _sum_int(
            by_type,
            "ambiguous_local_authority_candidate_entities",
        ),
        "policy_eligible_single_candidate_entities": _sum_int(
            by_type,
            "policy_eligible_single_candidate_entities",
        ),
        "policy_blocked_single_candidate_entities": _sum_int(
            by_type,
            "policy_blocked_single_candidate_entities",
        ),
        "automatic_claim_copy_entities": _sum_action(
            by_type,
            "automatic_claim_copy_entities",
        ),
        "source_context_repair_entities": _sum_action(
            by_type,
            "source_context_repair_entities",
        ),
        "manual_or_external_resolution_entities": _sum_action(
            by_type,
            "manual_or_external_resolution_entities",
        ),
        "person_like_policy_blocked_entities": _sum_action(
            by_type,
            "person_like_policy_blocked_entities",
        ),
        "unaccounted_document_entities": _sum_action(
            by_type,
            "unaccounted_document_entities",
        ),
        "source_context_gap_summary": _source_context_gap_summary(by_type),
        "truncated": any(
            item["source_rows_truncated"] or item["groups_truncated"] for item in by_type
        ),
        "by_type": by_type,
    }


def _row_payload(row: dict[str, Any]) -> dict[str, Any] | None:
    enrichment = row.get("document_authority_enrichment")
    if not isinstance(enrichment, dict):
        return None
    readiness = enrichment.get("local_authority_readiness")
    if not isinstance(readiness, dict):
        return None
    missing = int(enrichment.get("total_missing_document_entities") or 0)
    if missing <= 0:
        return None
    source_context_gaps = document_authority_source_context_gaps(
        row,
        total_missing=missing,
    )
    action_summary = _action_summary(enrichment, total_missing=missing)
    return {
        "entity_type": str(row.get("entity_type") or "unknown"),
        "total_missing_document_entities": missing,
        "sampled_document_entities": int(enrichment.get("sampled_document_entities") or 0),
        "sampled_entities_in_groups": int(enrichment.get("sampled_entities_in_groups") or 0),
        "source_rows_truncated": bool(enrichment.get("source_rows_truncated")),
        "groups_truncated": bool(enrichment.get("groups_truncated")),
        "entities_without_local_authority_candidates": int(
            readiness.get("entities_without_local_authority_candidates") or 0
        ),
        "ambiguous_local_authority_candidate_entities": int(
            readiness.get("ambiguous_local_authority_candidate_entities") or 0
        ),
        "policy_eligible_single_candidate_entities": int(
            readiness.get("policy_eligible_single_candidate_entities") or 0
        ),
        "policy_blocked_single_candidate_entities": int(
            readiness.get("policy_blocked_single_candidate_entities") or 0
        ),
        "person_like_entity_type": bool(readiness.get("person_like_entity_type")),
        "action_summary": action_summary,
        "source_context_gaps": source_context_gaps,
        "primary_source_context_gap": _primary_source_context_gap(source_context_gaps),
    }


def _action_summary(
    enrichment: dict[str, Any],
    *,
    total_missing: int,
) -> dict[str, Any]:
    value = enrichment.get("action_summary")
    if isinstance(value, dict):
        return dict(value)
    return {
        "total_missing_document_entities": total_missing,
        "accounted_document_entities": 0,
        "unaccounted_document_entities": total_missing,
        "automatic_claim_copy_entities": 0,
        "source_context_repair_entities": 0,
        "manual_or_external_resolution_entities": total_missing,
        "person_like_policy_blocked_entities": 0,
        "primary_action": "unknown",
        "actions": [],
    }


def _sum_int(rows: list[dict[str, Any]], key: str) -> int:
    return sum(int(item[key]) for item in rows)


def _sum_action(rows: list[dict[str, Any]], key: str) -> int:
    return sum(int((item.get("action_summary") or {}).get(key) or 0) for item in rows)


def _source_context_gap_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "no_source_context_spec_entities": _sum_source_context(
            rows,
            "no_source_context_spec_entities",
        ),
        "no_source_fact_row_entities": _sum_source_context(
            rows,
            "no_source_fact_row_entities",
        ),
        "source_name_mismatch_entities": _sum_source_context(
            rows,
            "source_name_mismatch_entities",
        ),
        "unique_source_context_match_entities": _sum_source_context(
            rows,
            "unique_source_context_match_entities",
        ),
        "ambiguous_source_context_match_entities": _sum_source_context(
            rows,
            "ambiguous_source_context_match_entities",
        ),
        "invalid_source_context_identifier_entities": _sum_source_context(
            rows,
            "invalid_source_context_identifier_entities",
        ),
        "unknown_source_context_entities": _sum_source_context(
            rows,
            "unknown_source_context_entities",
        ),
        "types_with_source_context_specs": sum(
            1 for item in rows if (item.get("source_context_gaps") or {}).get("has_specs")
        ),
        "types_without_source_context_specs": sum(
            1 for item in rows if not (item.get("source_context_gaps") or {}).get("has_specs")
        ),
        "truncated": any(
            bool((item.get("source_context_gaps") or {}).get("work_ids_truncated")) for item in rows
        ),
    }
    summary["by_reason"] = _source_context_gap_reasons(rows)
    return summary


def _source_context_gap_reasons(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    reasons: list[dict[str, Any]] = []
    for key in SOURCE_CONTEXT_GAP_KEYS:
        count = _sum_source_context(rows, key)
        if count <= 0:
            continue
        reasons.append(
            {
                "reason": key,
                "entities": count,
                "entity_types": [
                    item["entity_type"]
                    for item in rows
                    if int((item.get("source_context_gaps") or {}).get(key) or 0) > 0
                ],
            }
        )
    reasons.sort(key=lambda item: (-int(item["entities"]), item["reason"]))
    return reasons


def _primary_source_context_gap(source_context_gaps: dict[str, Any]) -> str | None:
    reasons = [
        (key, int(source_context_gaps.get(key) or 0))
        for key in SOURCE_CONTEXT_GAP_KEYS
        if int(source_context_gaps.get(key) or 0) > 0
    ]
    if not reasons:
        return None
    reasons.sort(key=lambda item: (-item[1], item[0]))
    return reasons[0][0]


def _sum_source_context(rows: list[dict[str, Any]], key: str) -> int:
    return sum(int((item.get("source_context_gaps") or {}).get(key) or 0) for item in rows)


def document_authority_source_context_gaps(
    row: dict[str, Any],
    *,
    total_missing: int,
) -> dict[str, Any]:
    diagnostics = row.get("document_context_identifier_claims")
    if not isinstance(diagnostics, dict):
        return _unknown_source_context_gaps(total_missing)
    by_entity_type = diagnostics.get("by_entity_type")
    if not isinstance(by_entity_type, list) or not by_entity_type:
        return {
            "has_specs": False,
            "specs": int(diagnostics.get("specs") or 0),
            "no_source_context_spec_entities": total_missing,
            "no_source_fact_row_entities": 0,
            "source_name_mismatch_entities": 0,
            "unique_source_context_match_entities": 0,
            "ambiguous_source_context_match_entities": 0,
            "invalid_source_context_identifier_entities": 0,
            "unknown_source_context_entities": 0,
            "work_ids_truncated": bool(diagnostics.get("specs_truncated")),
        }
    item = _diagnostic_entity_row(
        by_entity_type,
        str(row.get("entity_type") or ""),
    )
    if item is None:
        return _unknown_source_context_gaps(total_missing)
    explained = (
        int(item.get("missing_contexts_without_work_candidates") or 0)
        + int(item.get("missing_contexts_with_work_candidates") or 0)
        + int(item.get("unique_context_matches") or 0)
        + int(item.get("ambiguous_context_matches") or 0)
        + int(item.get("invalid_identifier_value_matches") or 0)
    )
    return {
        "has_specs": int(item.get("specs") or 0) > 0,
        "specs": int(item.get("specs") or 0),
        "eligible_specs": int(item.get("eligible_specs") or 0),
        "ineligible_specs": int(item.get("ineligible_specs") or 0),
        "document_entities_with_work_context": int(
            item.get("document_entities_with_work_context") or 0
        ),
        "source_fact_rows": int(item.get("source_fact_rows") or 0),
        "no_source_context_spec_entities": 0,
        "no_source_fact_row_entities": int(
            item.get("missing_contexts_without_work_candidates") or 0
        ),
        "source_name_mismatch_entities": int(
            item.get("missing_contexts_with_work_candidates") or 0
        ),
        "unique_source_context_match_entities": int(item.get("unique_context_matches") or 0),
        "ambiguous_source_context_match_entities": int(item.get("ambiguous_context_matches") or 0),
        "invalid_source_context_identifier_entities": int(
            item.get("invalid_identifier_value_matches") or 0
        ),
        "unknown_source_context_entities": max(total_missing - explained, 0),
        "work_ids_truncated": bool(item.get("work_ids_truncated")),
    }


def _diagnostic_entity_row(
    rows: list[Any],
    entity_type: str,
) -> dict[str, Any] | None:
    if not entity_type and len(rows) == 1 and isinstance(rows[0], dict):
        return rows[0]
    for item in rows:
        if not isinstance(item, dict):
            continue
        if str(item.get("target_entity_type") or "") == entity_type:
            return item
    return None


def _unknown_source_context_gaps(total_missing: int) -> dict[str, Any]:
    return {
        "has_specs": False,
        "specs": 0,
        "no_source_context_spec_entities": 0,
        "no_source_fact_row_entities": 0,
        "source_name_mismatch_entities": 0,
        "unique_source_context_match_entities": 0,
        "ambiguous_source_context_match_entities": 0,
        "invalid_source_context_identifier_entities": 0,
        "unknown_source_context_entities": total_missing,
        "work_ids_truncated": False,
    }


__all__ = [
    "document_authority_gap_rollup",
    "document_authority_source_context_gaps",
]
