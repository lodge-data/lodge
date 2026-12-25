"""Summary rollups for identity-resolution accuracy audits."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.identity_resolution.auditing.document_authority_summary import (
    document_authority_gap_rollup,
)

DOCUMENT_CONTEXT_MISMATCH_SAMPLE_LIMIT = 5


def identity_accuracy_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    entity_unique_claim_gaps = _reason_rollup(rows, "missing_entity_unique_claims")
    entity_unique_claim_warning_gaps = _entity_unique_claim_severity_rollup(
        entity_unique_claim_gaps["by_type"],
        severity_key="warning_count",
    )
    entity_unique_claim_info_gaps = _entity_unique_claim_severity_rollup(
        entity_unique_claim_gaps["by_type"],
        severity_key="info_count",
    )
    decision_quality = _decision_quality_rollup(rows)
    document_authority_gaps = document_authority_gap_rollup(rows)
    document_context_identifiers = _document_context_identifier_rollup(rows)
    return {
        "entity_type_count": len(rows),
        "active_entities": sum(int(row.get("active_entities") or 0) for row in rows),
        "types_without_contract": sum(1 for row in rows if row.get("contract") is None),
        "types_with_source_defined_contract": sum(
            1 for row in rows if row.get("contract") and row["contract"].get("source_defined")
        ),
        "types_with_unmerged_near_duplicates": sum(
            1
            for row in rows
            if any(
                item.get("reason") == "latest_run_review_candidates"
                for item in row.get("why_not_merged") or []
            )
        ),
        "types_with_entity_unique_claim_gaps": entity_unique_claim_gaps["types"],
        "entity_unique_claim_gap_entities": entity_unique_claim_gaps["count"],
        "entity_unique_claim_gap_by_type": entity_unique_claim_gaps["by_type"],
        "types_with_entity_unique_claim_warning_gaps": (entity_unique_claim_warning_gaps["types"]),
        "entity_unique_claim_warning_gap_entities": (entity_unique_claim_warning_gaps["count"]),
        "entity_unique_claim_warning_gap_by_type": (entity_unique_claim_warning_gaps["by_type"]),
        "types_with_entity_unique_claim_info_gaps": entity_unique_claim_info_gaps["types"],
        "entity_unique_claim_info_gap_entities": entity_unique_claim_info_gaps["count"],
        "entity_unique_claim_info_gap_by_type": entity_unique_claim_info_gaps["by_type"],
        "types_with_source_projection_type_mismatches": sum(
            1
            for row in rows
            if int((row.get("source_projection_type_mismatches") or {}).get("count") or 0) > 0
        ),
        "types_with_relationship_identifier_gaps": sum(
            1
            for row in rows
            if int(
                (row.get("relationship_identifier_coverage") or {}).get(
                    "rows_missing_target_id_with_name"
                )
                or 0
            )
            > 0
        ),
        "types_with_invalid_source_identity_definitions": sum(
            1
            for row in rows
            if int((row.get("source_mappings") or {}).get("invalid_source_definition_count") or 0)
            > 0
        ),
        "types_with_activation_gate_blocked": sum(
            1
            for row in rows
            if any(
                item.get("reason") == "latest_run_activation_gate_blocked"
                for item in row.get("why_not_merged") or []
            )
        ),
        "types_with_conflicting_identifier_claims": sum(
            1 for row in rows if bool(row.get("conflicting_claim_entities") or {})
        ),
        "document_authority_gap_summary": document_authority_gaps,
        "document_context_identifier_summary": document_context_identifiers,
        **decision_quality,
    }


def _sum_int(rows: list[dict[str, Any]], key: str) -> int:
    return sum(int(item[key]) for item in rows)


def _decision_quality_rollup(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: list[dict[str, Any]] = []
    for row in rows:
        quality = row.get("decision_quality") or {}
        accepted_non_contract = int(quality.get("accepted_non_contract") or 0)
        unsafe = int(quality.get("unsafe_accepted_non_contract") or 0)
        if accepted_non_contract <= 0 and unsafe <= 0:
            continue
        by_type.append(
            {
                "entity_type": str(row.get("entity_type") or "unknown"),
                "accepted_non_contract": accepted_non_contract,
                "accepted_review_backed": int(quality.get("accepted_review_backed") or 0),
                "unsafe_accepted_non_contract": unsafe,
            }
        )
    by_type.sort(
        key=lambda item: (
            -int(item["unsafe_accepted_non_contract"]),
            -int(item["accepted_non_contract"]),
            item["entity_type"],
        )
    )
    return {
        "accepted_resolution_decisions": sum(
            int((row.get("decision_quality") or {}).get("accepted_total") or 0) for row in rows
        ),
        "accepted_contract_backed_decisions": sum(
            int((row.get("decision_quality") or {}).get("accepted_contract_backed") or 0)
            for row in rows
        ),
        "accepted_review_backed_decisions": sum(
            int((row.get("decision_quality") or {}).get("accepted_review_backed") or 0)
            for row in rows
        ),
        "accepted_non_contract_decisions": sum(
            int((row.get("decision_quality") or {}).get("accepted_non_contract") or 0)
            for row in rows
        ),
        "unsafe_accepted_non_contract_decisions": sum(
            int((row.get("decision_quality") or {}).get("unsafe_accepted_non_contract") or 0)
            for row in rows
        ),
        "stale_contract_backed_decisions": sum(
            int((row.get("decision_quality") or {}).get("stale_contract_backed_decisions") or 0)
            for row in rows
        ),
        "types_with_review_backed_decisions": sum(
            1
            for row in rows
            if int((row.get("decision_quality") or {}).get("accepted_review_backed") or 0) > 0
        ),
        "types_with_unsafe_accepted_decisions": sum(
            1
            for row in rows
            if int((row.get("decision_quality") or {}).get("unsafe_accepted_non_contract") or 0) > 0
        ),
        "types_with_stale_contract_backed_decisions": sum(
            1
            for row in rows
            if int((row.get("decision_quality") or {}).get("stale_contract_backed_decisions") or 0)
            > 0
        ),
        "accepted_non_contract_decisions_by_type": by_type,
    }


def _document_context_identifier_rollup(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: list[dict[str, Any]] = []
    for row in rows:
        diagnostics = row.get("document_context_identifier_claims")
        if not isinstance(diagnostics, dict):
            continue
        entity_type_rows = diagnostics.get("by_entity_type")
        if not isinstance(entity_type_rows, list):
            continue
        spec_health = _document_context_spec_health_by_type(diagnostics)
        for item in entity_type_rows:
            if not isinstance(item, dict):
                continue
            document_entities = int(item.get("document_entities_with_work_context") or 0)
            if document_entities <= 0:
                continue
            entity_type = str(item.get("target_entity_type") or row.get("entity_type") or "unknown")
            by_type.append(
                {
                    "entity_type": entity_type,
                    "document_entities_with_work_context": document_entities,
                    "unique_context_matches": int(item.get("unique_context_matches") or 0),
                    "ambiguous_context_matches": int(item.get("ambiguous_context_matches") or 0),
                    "missing_context_matches": int(item.get("missing_context_matches") or 0),
                    "missing_contexts_with_work_candidates": int(
                        item.get("missing_contexts_with_work_candidates") or 0
                    ),
                    "missing_contexts_without_work_candidates": int(
                        item.get("missing_contexts_without_work_candidates") or 0
                    ),
                    "invalid_identifier_value_matches": int(
                        item.get("invalid_identifier_value_matches") or 0
                    ),
                    "source_fact_rows": int(item.get("source_fact_rows") or 0),
                    "rows_with_target_id": int(item.get("rows_with_target_id") or 0),
                    "rows_with_target_name": int(item.get("rows_with_target_name") or 0),
                    "candidate_rows_with_id_and_name": int(
                        item.get("candidate_rows_with_id_and_name") or 0
                    ),
                    "distinct_work_ids": int(item.get("distinct_work_ids") or 0),
                    "work_ids_evaluated": int(item.get("work_ids_evaluated") or 0),
                    "work_ids_truncated": bool(item.get("work_ids_truncated")),
                    "specs": int(item.get("specs") or 0),
                    **spec_health.get(
                        entity_type,
                        _empty_document_context_spec_health(),
                    ),
                    "candidate_name_mismatch_sample_details": (
                        _document_context_mismatch_sample_details(
                            diagnostics,
                            entity_type=entity_type,
                        )
                    ),
                }
            )
    by_type.sort(
        key=lambda item: (
            -int(item["missing_context_matches"]),
            -int(item["ambiguous_context_matches"]),
            item["entity_type"],
        )
    )
    total_document_entities = _sum_int(by_type, "document_entities_with_work_context")
    total_unique = _sum_int(by_type, "unique_context_matches")
    return {
        "types": len(by_type),
        "document_entities_with_work_context": total_document_entities,
        "unique_context_matches": total_unique,
        "ambiguous_context_matches": _sum_int(by_type, "ambiguous_context_matches"),
        "missing_context_matches": _sum_int(by_type, "missing_context_matches"),
        "missing_contexts_with_work_candidates": _sum_int(
            by_type, "missing_contexts_with_work_candidates"
        ),
        "missing_contexts_without_work_candidates": _sum_int(
            by_type, "missing_contexts_without_work_candidates"
        ),
        "invalid_identifier_value_matches": _sum_int(by_type, "invalid_identifier_value_matches"),
        "candidate_rows_with_id_and_name": _sum_int(by_type, "candidate_rows_with_id_and_name"),
        "specs_evaluated": _sum_int(by_type, "specs_evaluated"),
        "eligible_specs": _sum_int(by_type, "eligible_specs"),
        "ineligible_specs": _sum_int(by_type, "ineligible_specs"),
        "specs_with_no_source_rows": _sum_int(by_type, "specs_with_no_source_rows"),
        "specs_with_source_rows_but_no_target_ids": _sum_int(
            by_type, "specs_with_source_rows_but_no_target_ids"
        ),
        "specs_with_target_ids_but_no_names": _sum_int(
            by_type, "specs_with_target_ids_but_no_names"
        ),
        "candidate_rows_missing_target_name": _sum_int(
            by_type, "candidate_rows_missing_target_name"
        ),
        "specs_with_candidate_rows": _sum_int(by_type, "specs_with_candidate_rows"),
        "specs_with_candidate_name_mismatches": _sum_int(
            by_type, "specs_with_candidate_name_mismatches"
        ),
        "candidate_name_mismatch_samples": _sum_int(by_type, "candidate_name_mismatch_samples"),
        "candidate_name_mismatch_sample_details": _bounded_document_context_samples(by_type),
        "specs_with_unique_context_matches": _sum_int(by_type, "specs_with_unique_context_matches"),
        "specs_with_ambiguous_context_matches": _sum_int(
            by_type, "specs_with_ambiguous_context_matches"
        ),
        "specs_with_candidate_rows_but_no_context_matches": _sum_int(
            by_type, "specs_with_candidate_rows_but_no_context_matches"
        ),
        "context_match_coverage_ratio": (
            round(total_unique / total_document_entities, 6) if total_document_entities else None
        ),
        "truncated": any(item["work_ids_truncated"] for item in by_type),
        "by_type": by_type,
    }


def _document_context_spec_health_by_type(
    diagnostics: dict[str, Any],
) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for spec in diagnostics.get("by_spec") or []:
        if not isinstance(spec, dict):
            continue
        entity_type = str(spec.get("target_entity_type") or "")
        if not entity_type:
            continue
        target = counts.setdefault(entity_type, _empty_document_context_spec_health())
        target["specs_evaluated"] += 1
        if spec.get("eligible_for_backfill"):
            target["eligible_specs"] += 1
        else:
            target["ineligible_specs"] += 1
        source_rows = int(spec.get("source_fact_rows") or 0)
        rows_with_target_id = int(spec.get("rows_with_target_id") or 0)
        rows_with_target_name = int(spec.get("rows_with_target_name") or 0)
        candidate_rows = int(spec.get("candidate_rows_with_id_and_name") or 0)
        unique_matches = int(spec.get("unique_context_matches") or 0)
        ambiguous_matches = int(spec.get("ambiguous_context_matches") or 0)
        if source_rows <= 0:
            target["specs_with_no_source_rows"] += 1
        elif rows_with_target_id <= 0:
            target["specs_with_source_rows_but_no_target_ids"] += 1
        elif rows_with_target_name <= 0:
            target["specs_with_target_ids_but_no_names"] += 1
        target["candidate_rows_missing_target_name"] += max(
            rows_with_target_id - candidate_rows,
            0,
        )
        if candidate_rows > 0:
            target["specs_with_candidate_rows"] += 1
            if unique_matches <= 0 and ambiguous_matches <= 0:
                target["specs_with_candidate_rows_but_no_context_matches"] += 1
        if unique_matches > 0:
            target["specs_with_unique_context_matches"] += 1
        if ambiguous_matches > 0:
            target["specs_with_ambiguous_context_matches"] += 1
        samples = spec.get("candidate_name_mismatch_samples")
        sample_count = len(samples) if isinstance(samples, list) else 0
        if sample_count:
            target["specs_with_candidate_name_mismatches"] += 1
            target["candidate_name_mismatch_samples"] += sample_count
    return counts


def _document_context_mismatch_sample_details(
    diagnostics: dict[str, Any],
    *,
    entity_type: str,
) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for spec in diagnostics.get("by_spec") or []:
        if not isinstance(spec, dict):
            continue
        if str(spec.get("target_entity_type") or "") != entity_type:
            continue
        for sample in spec.get("candidate_name_mismatch_samples") or []:
            if not isinstance(sample, dict):
                continue
            details.append(
                {
                    "fact_mapping_id": spec.get("fact_mapping_id"),
                    "target_namespace_name": spec.get("target_namespace_name"),
                    "target_id_column": spec.get("target_id_column"),
                    "target_name_column": spec.get("target_name_column"),
                    **sample,
                }
            )
            if len(details) >= DOCUMENT_CONTEXT_MISMATCH_SAMPLE_LIMIT:
                return details
    return details


def _bounded_document_context_samples(
    by_type: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for row in by_type:
        for sample in row.get("candidate_name_mismatch_sample_details") or []:
            if not isinstance(sample, dict):
                continue
            details.append({"entity_type": row.get("entity_type"), **sample})
            if len(details) >= DOCUMENT_CONTEXT_MISMATCH_SAMPLE_LIMIT:
                return details
    return details


def _empty_document_context_spec_health() -> dict[str, int]:
    return {
        "specs_evaluated": 0,
        "eligible_specs": 0,
        "ineligible_specs": 0,
        "specs_with_no_source_rows": 0,
        "specs_with_source_rows_but_no_target_ids": 0,
        "specs_with_target_ids_but_no_names": 0,
        "candidate_rows_missing_target_name": 0,
        "specs_with_candidate_rows": 0,
        "specs_with_candidate_name_mismatches": 0,
        "candidate_name_mismatch_samples": 0,
        "specs_with_unique_context_matches": 0,
        "specs_with_ambiguous_context_matches": 0,
        "specs_with_candidate_rows_but_no_context_matches": 0,
    }


def _reason_rollup(rows: list[dict[str, Any]], reason_name: str) -> dict[str, Any]:
    by_type: list[dict[str, Any]] = []
    for row in rows:
        reasons = [
            item for item in row.get("why_not_merged") or [] if item.get("reason") == reason_name
        ]
        count = sum(int(item.get("count") or 0) for item in reasons)
        if count <= 0:
            continue
        item = {
            "entity_type": str(row.get("entity_type") or "unknown"),
            "count": count,
            "active_entities": int(row.get("active_entities") or 0),
            "strategy": (row.get("contract") or {}).get("strategy"),
            **_contract_identifier_roles(row.get("contract") or {}),
        }
        if reason_name == "missing_entity_unique_claims":
            warning_count = sum(_entity_unique_warning_count(reason) for reason in reasons)
            item["warning_count"] = min(warning_count, count)
            item["info_count"] = max(count - warning_count, 0)
        by_type.append(item)
    by_type.sort(key=lambda item: (-int(item["count"]), item["entity_type"]))
    return {
        "types": len(by_type),
        "count": sum(int(item["count"]) for item in by_type),
        "by_type": by_type,
    }


def _entity_unique_claim_severity_rollup(
    by_type: list[dict[str, Any]],
    *,
    severity_key: str,
) -> dict[str, Any]:
    rows = [
        {**item, "count": int(item.get(severity_key) or 0)}
        for item in by_type
        if int(item.get(severity_key) or 0) > 0
    ]
    return {
        "types": len(rows),
        "count": sum(int(item["count"]) for item in rows),
        "by_type": rows,
    }


def _entity_unique_warning_count(reason: dict[str, Any]) -> int:
    if "warning_count" in reason:
        return max(int(reason.get("warning_count") or 0), 0)
    return int(reason.get("count") or 0)


def _contract_identifier_roles(contract: dict[str, Any]) -> dict[str, list[str]]:
    roles: dict[str, set[str]] = {
        "entity_unique_namespaces": set(),
        "weak_signal_namespaces": set(),
    }
    for item in (contract.get("identifier_role_config") or {}).get("namespaces") or []:
        if not isinstance(item, dict):
            continue
        namespace = str(item.get("namespace") or "").strip()
        if not namespace:
            continue
        role = str(item.get("role") or "").strip()
        if role == "entity_unique":
            roles["entity_unique_namespaces"].add(namespace)
        elif role in {"weak_signal", "weak"}:
            roles["weak_signal_namespaces"].add(namespace)
    for namespace in _namespace_list(contract.get("hard_identifier_namespaces")):
        value = str(namespace or "").strip()
        if value:
            roles["entity_unique_namespaces"].add(value)
    for namespace in _namespace_list(contract.get("weak_identifier_namespaces")):
        value = str(namespace or "").strip()
        if value:
            roles["weak_signal_namespaces"].add(value)
    return {key: sorted(values) for key, values in roles.items()}


def _namespace_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []
