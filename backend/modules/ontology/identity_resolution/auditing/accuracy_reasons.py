"""Reason rollups for identity-resolution accuracy audits."""

from __future__ import annotations

from typing import Any


def why_not_merged(
    row: dict[str, Any],
    activation_metrics: dict[str, Any],
) -> list[dict[str, Any]]:
    entity_count = int(row.get("active_entities") or 0)
    contract = row.get("contract")
    if contract is None:
        return [{"reason": "no_active_contract", "count": entity_count}]
    reasons = _contract_reasons(contract, entity_count, activation_metrics, row)
    source_mappings = row.get("source_mappings") or {}
    source_type_mismatches = int(
        (row.get("source_projection_type_mismatches") or {}).get("count") or 0
    )
    if source_type_mismatches > 0:
        reasons.append(
            {
                "reason": "source_projection_type_mismatch",
                "count": source_type_mismatches,
            }
        )
    invalid_mapping_definitions = int(source_mappings.get("invalid_source_definition_count") or 0)
    if invalid_mapping_definitions > 0:
        reasons.append(
            {
                "reason": "invalid_source_identity_definition",
                "count": invalid_mapping_definitions,
            }
        )
    missing_relationship_ids = int(
        (row.get("relationship_identifier_coverage") or {}).get("rows_missing_target_id_with_name")
        or 0
    )
    if missing_relationship_ids > 0:
        reasons.append(
            {
                "reason": "relationship_source_missing_target_identifiers",
                "count": missing_relationship_ids,
                "unit": "source_rows",
            }
        )
    missing_mapping_definitions = int(source_mappings.get("active_mapping_count") or 0) - int(
        source_mappings.get("source_defined_mapping_count") or 0
    )
    if missing_mapping_definitions > 0:
        reasons.append(
            {
                "reason": "source_mappings_missing_identity_resolution",
                "count": missing_mapping_definitions,
            }
        )
    latest_run = row.get("latest_run") or {}
    run_counts = latest_run.get("counts") or {}
    review_total = _latest_run_unresolved_review_count(latest_run, run_counts)
    if review_total > 0:
        # Review candidates are the complete, uncapped set (no qa_sample bound),
        # so they are always reported as review candidates -- never a "bounded QA
        # sample", a concept the review queue no longer implements.
        reasons.append({"reason": "latest_run_review_candidates", "count": review_total})
    gate = (latest_run.get("metadata_json") or {}).get("activation_gate") or {}
    if gate.get("blocked"):
        reasons.append(
            {
                "reason": "latest_run_activation_gate_blocked",
                "count": int(run_counts.get("auto_merge") or 0),
                "details": list(gate.get("reasons") or []),
            }
        )
    return reasons


def _latest_run_unresolved_review_count(
    latest_run: dict[str, Any],
    run_counts: dict[str, Any],
) -> int:
    if "unresolved_review_candidates" in latest_run:
        return int(latest_run.get("unresolved_review_candidates") or 0)
    return int(run_counts.get("review_total") or run_counts.get("review") or 0)


def _contract_reasons(
    contract: dict[str, Any],
    entity_count: int,
    activation_metrics: dict[str, Any],
    row: dict[str, Any],
) -> list[dict[str, Any]]:
    reasons: list[dict[str, Any]] = []
    if contract.get("strategy") == "disabled":
        reasons.append({"reason": "strategy_disabled", "count": entity_count})
    if not activation_metrics.get("entity_unique_claim_namespaces") and not activation_metrics.get(
        "composite_keys"
    ):
        reasons.append({"reason": "no_entity_unique_evidence_path", "count": entity_count})
    missing_source_identity = entity_count - int(
        activation_metrics.get("source_identity_covered_entities")
        or activation_metrics.get("entity_unique_claim_covered_entities")
        or 0
    )
    if activation_metrics.get("entity_unique_claim_namespaces") and missing_source_identity > 0:
        breakdown = dict(row.get("missing_entity_unique_claim_breakdown") or {})
        warning_count = (
            _missing_entity_unique_warning_count(breakdown)
            if breakdown
            else missing_source_identity
        )
        reason: dict[str, Any] = {
            "reason": "missing_entity_unique_claims",
            "count": missing_source_identity,
        }
        if warning_count != missing_source_identity:
            reason["warning_count"] = warning_count
            reason["breakdown"] = breakdown
        reasons.append(reason)
    if activation_metrics.get("composite_keys"):
        missing_composite = _missing_composite_key_entities(
            entity_count,
            activation_metrics["composite_keys"],
        )
        if missing_composite > 0 and missing_source_identity > 0:
            reasons.append(
                {
                    "reason": "missing_complete_source_key",
                    "count": min(missing_composite, missing_source_identity),
                }
            )
    return reasons


def _missing_entity_unique_warning_count(breakdown: dict[str, Any]) -> int:
    return max(
        int(breakdown.get("source_mapping_unexplained_entities") or 0)
        + int(breakdown.get("document_duplicate_name_entities") or 0)
        + int(breakdown.get("semantic_or_unscoped_entities") or 0),
        0,
    )


def _missing_composite_key_entities(
    entity_count: int,
    composite_keys: dict[str, Any],
) -> int:
    scoped_keys = [
        item
        for item in composite_keys.values()
        if int((item or {}).get("entities_in_scope") or 0) > 0
    ]
    if not scoped_keys:
        return entity_count
    return sum(
        max(
            int((item or {}).get("entities_in_scope") or 0)
            - int((item or {}).get("entities_with_complete_key") or 0),
            0,
        )
        for item in scoped_keys
    )


__all__ = ["why_not_merged"]
