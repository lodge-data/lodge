"""Gate findings for identity-resolution accuracy audits."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.identity_resolution.auditing.document_authority_summary import (
    document_authority_source_context_gaps,
)


def identity_accuracy_findings(
    rows: list[dict[str, Any]],
    *,
    document_claim_gap_severity: str = "info",
) -> list[dict[str, Any]]:
    document_gap_severity = _validated_document_gap_severity(document_claim_gap_severity)
    findings: list[dict[str, Any]] = []
    for row in rows:
        entity_type = str(row.get("entity_type") or "unknown")
        entity_count = int(row.get("active_entities") or 0)
        if row.get("contract") is None:
            findings.append(
                _finding(
                    "identity_resolution_contract_missing",
                    entity_type=entity_type,
                    message="Active entity type has no resolution contract.",
                    active_entities=entity_count,
                )
            )

        source_mismatches = int(
            (row.get("source_projection_type_mismatches") or {}).get("count") or 0
        )
        if source_mismatches:
            findings.append(
                _finding(
                    "identity_source_projection_type_mismatch",
                    entity_type=entity_type,
                    message=(
                        "Active source projected entities into a type its mapping does not own."
                    ),
                    count=source_mismatches,
                )
            )

        source_mappings = row.get("source_mappings") or {}
        invalid_source_definitions = int(
            source_mappings.get("invalid_source_definition_count") or 0
        )
        if invalid_source_definitions:
            findings.append(
                _finding(
                    "identity_source_definition_invalid",
                    entity_type=entity_type,
                    message="Active source mappings have invalid identity-resolution definitions.",
                    count=invalid_source_definitions,
                )
            )

        missing_relationship_ids = int(
            (row.get("relationship_identifier_coverage") or {}).get(
                "rows_missing_target_id_with_name"
            )
            or 0
        )
        if missing_relationship_ids:
            findings.append(
                _finding(
                    "identity_relationship_target_identifier_gap",
                    entity_type=entity_type,
                    message=(
                        "Relationship source rows name target entities without source "
                        "identifier values."
                    ),
                    source_rows=missing_relationship_ids,
                )
            )

        if row.get("conflicting_claim_entities"):
            findings.append(
                _finding(
                    "identity_conflicting_identifier_claims",
                    entity_type=entity_type,
                    message="Entities carry conflicting active identifier claims.",
                    namespaces=sorted(row["conflicting_claim_entities"]),
                )
            )

        authority_gap = _document_authority_enrichment_gap(row)
        if authority_gap is not None:
            findings.append(authority_gap)
        authority_source_gap = _document_authority_source_gap(row)
        if authority_source_gap is not None:
            findings.append(authority_source_gap)

        decision_quality = row.get("decision_quality") or {}
        unsafe_accepted = int(decision_quality.get("unsafe_accepted_non_contract") or 0)
        if unsafe_accepted > 0:
            findings.append(
                _finding(
                    "identity_resolution_unsafe_accepted_decisions",
                    entity_type=entity_type,
                    message=(
                        "Accepted resolution decisions include non-contract-backed "
                        "merges that are not safe for automatic identity resolution."
                    ),
                    count=unsafe_accepted,
                    accepted_unprotected_non_contract=int(
                        decision_quality.get("accepted_unprotected_non_contract") or 0
                    ),
                    accepted_person_like_non_contract=int(
                        decision_quality.get("accepted_person_like_non_contract") or 0
                    ),
                    samples=list(decision_quality.get("unsafe_accepted_samples") or []),
                )
            )
        stale_contract_backed = int(decision_quality.get("stale_contract_backed_decisions") or 0)
        if stale_contract_backed > 0:
            findings.append(
                _finding(
                    "identity_resolution_stale_contract_backed_decisions",
                    entity_type=entity_type,
                    message=(
                        "Accepted hard-identifier resolution decisions are missing "
                        "current active identifier-claim evidence for the exact "
                        "namespace and normalized value."
                    ),
                    count=stale_contract_backed,
                    stale_source_hard_identifier_decisions=int(
                        decision_quality.get("stale_source_hard_identifier_decisions") or 0
                    ),
                    stale_candidate_hard_identifier_decisions=int(
                        decision_quality.get("stale_candidate_hard_identifier_decisions") or 0
                    ),
                    samples=list(decision_quality.get("stale_contract_backed_samples") or []),
                )
            )

        for reason in row.get("why_not_merged") or []:
            reason_name = str(reason.get("reason") or "")
            if reason_name == "missing_entity_unique_claims":
                missing_count = int(reason.get("count") or 0)
                warning_count = _missing_entity_unique_warning_count(reason)
                info_count = max(missing_count - warning_count, 0)
                if warning_count > 0:
                    findings.append(
                        _missing_entity_unique_finding(
                            row,
                            entity_type=entity_type,
                            entity_count=entity_count,
                            severity="warning",
                            count=warning_count,
                            observed_count=missing_count,
                            reason=reason,
                        )
                    )
                if info_count <= 0:
                    continue
                for severity, count in _missing_entity_unique_info_counts(
                    reason,
                    info_count=info_count,
                    document_gap_severity=document_gap_severity,
                ):
                    findings.append(
                        _missing_entity_unique_finding(
                            row,
                            entity_type=entity_type,
                            entity_count=entity_count,
                            severity=severity,
                            count=count,
                            observed_count=missing_count,
                            reason=reason,
                        )
                    )
            elif reason_name == "latest_run_review_candidates":
                findings.append(
                    _finding(
                        "identity_resolution_review_candidates_unresolved",
                        entity_type=entity_type,
                        message="Latest resolution run left review candidates unresolved.",
                        count=int(reason.get("count") or 0),
                    )
                )
            elif reason_name == "latest_run_activation_gate_blocked":
                findings.append(
                    _finding(
                        "identity_resolution_activation_gate_blocked",
                        entity_type=entity_type,
                        message="Latest resolution run was blocked by activation gates.",
                        count=int(reason.get("count") or 0),
                        details=list(reason.get("details") or []),
                    )
                )
    return findings


def _validated_document_gap_severity(value: str) -> str:
    normalized = str(value or "info").strip().lower()
    if normalized not in {"info", "warning", "error"}:
        raise ValueError("document_claim_gap_severity must be info, warning, or error")
    return normalized


def _missing_entity_unique_info_counts(
    reason: dict[str, Any],
    *,
    info_count: int,
    document_gap_severity: str,
) -> list[tuple[str, int]]:
    document_entities = int((reason.get("breakdown") or {}).get("document_entities") or 0)
    promoted_document_count = min(max(document_entities, 0), info_count)
    remaining_info_count = max(info_count - promoted_document_count, 0)
    counts: list[tuple[str, int]] = []
    if document_gap_severity == "info":
        if info_count > 0:
            counts.append(("info", info_count))
        return counts
    if remaining_info_count > 0:
        counts.append(("info", remaining_info_count))
    if promoted_document_count > 0:
        counts.append((document_gap_severity, promoted_document_count))
    return counts


def _document_authority_enrichment_gap(row: dict[str, Any]) -> dict[str, Any] | None:
    enrichment = row.get("document_authority_enrichment")
    if not isinstance(enrichment, dict):
        return None
    readiness = enrichment.get("local_authority_readiness")
    if not isinstance(readiness, dict):
        return None
    eligible_entities = int(readiness.get("policy_eligible_single_candidate_entities") or 0)
    eligible_groups = int(readiness.get("policy_eligible_single_candidate_groups") or 0)
    if eligible_entities <= 0 and eligible_groups <= 0:
        return None
    return _finding(
        "identity_document_authority_claims_unapplied",
        entity_type=str(row.get("entity_type") or "unknown"),
        message=(
            "Document entities have deterministic non-person local authority "
            "identifier claims available but not applied."
        ),
        count=eligible_entities,
        groups=eligible_groups,
        requested_namespaces=list(enrichment.get("requested_namespaces") or []),
        samples=list(enrichment.get("groups") or []),
    )


def _document_authority_source_gap(row: dict[str, Any]) -> dict[str, Any] | None:
    enrichment = row.get("document_authority_enrichment")
    if not isinstance(enrichment, dict):
        return None
    total_missing = int(enrichment.get("total_missing_document_entities") or 0)
    if total_missing <= 0:
        return None
    source_context = document_authority_source_context_gaps(
        row,
        total_missing=total_missing,
    )
    actionable_count = (
        int(source_context.get("no_source_context_spec_entities") or 0)
        + int(source_context.get("no_source_fact_row_entities") or 0)
        + int(source_context.get("source_name_mismatch_entities") or 0)
        + int(source_context.get("ambiguous_source_context_match_entities") or 0)
        + int(source_context.get("invalid_source_context_identifier_entities") or 0)
        + int(source_context.get("unknown_source_context_entities") or 0)
    )
    if actionable_count <= 0:
        return None
    return _finding(
        "identity_document_authority_source_gap",
        entity_type=str(row.get("entity_type") or "unknown"),
        message=(
            "Document entities need source-defined authority coverage before "
            "deterministic identifier claims can be applied."
        ),
        severity="info",
        count=actionable_count,
        requested_namespaces=list(enrichment.get("requested_namespaces") or []),
        source_context_gaps=source_context,
        action_summary=dict(enrichment.get("action_summary") or {}),
        samples=list(enrichment.get("groups") or []),
    )


def _finding(
    code: str,
    *,
    entity_type: str,
    message: str,
    severity: str = "error",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "severity": severity,
        "code": code,
        "message": message,
        "entity_type": entity_type,
        **extra,
    }


def _missing_entity_unique_finding(
    row: dict[str, Any],
    *,
    entity_type: str,
    entity_count: int,
    severity: str,
    count: int,
    observed_count: int,
    reason: dict[str, Any],
) -> dict[str, Any]:
    extra = _missing_entity_unique_finding_extra(row, reason)
    return _finding(
        "identity_entity_unique_claim_gap",
        entity_type=entity_type,
        message=("Active entities are missing contract-defined entity-unique identifier claims."),
        severity=severity,
        count=count,
        observed_count=observed_count,
        active_entities=entity_count,
        missing_ratio=_ratio(count, entity_count),
        observed_missing_ratio=_ratio(observed_count, entity_count),
        entity_unique_namespaces=_entity_unique_namespaces(row),
        coverage_by_namespace=_coverage_by_namespace(row),
        breakdown=dict(reason.get("breakdown") or {}),
        samples=list(row.get("missing_entity_unique_claim_samples") or []),
        **extra,
    )


def _missing_entity_unique_finding_extra(
    row: dict[str, Any],
    reason: dict[str, Any],
) -> dict[str, Any]:
    breakdown = reason.get("breakdown") or {}
    extra: dict[str, Any] = {}
    if int(breakdown.get("scoped_unresolved_target_entities") or 0) > 0:
        scoped_targets = row.get("scoped_unresolved_targets")
        if isinstance(scoped_targets, dict):
            extra["scoped_unresolved_targets"] = scoped_targets
    if int(breakdown.get("document_entities") or 0) <= 0:
        return extra
    diagnostics = row.get("document_context_identifier_claims")
    if not isinstance(diagnostics, dict):
        return extra
    extra["document_context_identifier_claims"] = diagnostics
    enrichment = row.get("document_authority_enrichment")
    if isinstance(enrichment, dict):
        extra["document_authority_enrichment"] = enrichment
    return extra


def _missing_entity_unique_warning_count(reason: dict[str, Any]) -> int:
    if "warning_count" in reason:
        return max(int(reason.get("warning_count") or 0), 0)
    return int(reason.get("count") or 0)


def _entity_unique_namespaces(row: dict[str, Any]) -> list[str]:
    source_mappings = row.get("source_mappings") or {}
    expected = source_mappings.get("expected_identifier_namespaces")
    if isinstance(expected, list) and expected:
        return sorted(str(item) for item in expected if item)

    contract = row.get("contract") or {}
    namespaces: set[str] = set()
    role_config = contract.get("identifier_role_config") or {}
    for item in role_config.get("namespaces") or []:
        if not isinstance(item, dict):
            continue
        if item.get("role") != "entity_unique":
            continue
        namespace = str(item.get("namespace") or "").strip()
        if namespace:
            namespaces.add(namespace)
    for namespace in contract.get("hard_identifier_namespaces") or []:
        value = str(namespace or "").strip()
        if value:
            namespaces.add(value)
    return sorted(namespaces)


def _coverage_by_namespace(row: dict[str, Any]) -> dict[str, Any]:
    coverage = row.get("identifier_claim_coverage") or {}
    namespaces = _entity_unique_namespaces(row)
    return {
        namespace: coverage.get(
            namespace,
            {
                "claim_count": 0,
                "coverage_ratio": 0.0,
                "distinct_values": 0,
                "entities_with_claim": 0,
            },
        )
        for namespace in namespaces
    }


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 6)
