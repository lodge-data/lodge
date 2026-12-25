"""Compact health summaries for ontology path audits."""

from __future__ import annotations

from typing import Any

RUNTIME_STAGE_SAMPLE_LIMIT = 5


def path_audit_summary(
    *,
    findings: list[dict[str, Any]],
    stage_timings: dict[str, float],
    materialization: dict[str, Any],
    entity_projection: dict[str, Any],
    resolution: dict[str, Any],
    relationships: dict[str, Any],
    semantic: dict[str, Any],
    network_projection: dict[str, Any],
) -> dict[str, Any]:
    return {
        "findings": _finding_summary(findings),
        "runtime": _runtime_summary(stage_timings),
        "materialization": _materialization_summary(materialization),
        "entity_projection": _entity_projection_summary(entity_projection),
        "resolution": _resolution_summary(resolution),
        "relationships": _relationship_summary(relationships),
        "semantic_relationship_projection": _semantic_summary(semantic),
        "network_projection": _network_projection_summary(network_projection),
    }


def _finding_summary(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_severity: dict[str, int] = {}
    by_code: dict[str, int] = {}
    for finding in findings:
        severity = str(finding.get("severity") or "unknown")
        code = str(finding.get("code") or "unknown")
        by_severity[severity] = by_severity.get(severity, 0) + 1
        by_code[code] = by_code.get(code, 0) + 1
    return {
        "total": len(findings),
        "errors": by_severity.get("error", 0),
        "warnings": by_severity.get("warning", 0),
        "info": by_severity.get("info", 0),
        "by_severity": dict(sorted(by_severity.items())),
        "by_code": dict(sorted(by_code.items())),
    }


def _runtime_summary(stage_timings: dict[str, float]) -> dict[str, Any]:
    total_seconds = sum(float(value) for value in stage_timings.values())
    ranked_stages = sorted(
        stage_timings.items(),
        key=lambda item: (-float(item[1]), item[0]),
    )
    slowest_stage = ranked_stages[0] if ranked_stages else None
    return {
        "stage_count": len(stage_timings),
        "total_stage_seconds": round(total_seconds, 3),
        "slowest_stage": slowest_stage[0] if slowest_stage else None,
        "slowest_stage_seconds": round(float(slowest_stage[1]), 3) if slowest_stage else 0.0,
        "slowest_stages": [
            {
                "stage": stage,
                "seconds": round(float(seconds), 3),
                "share": round(float(seconds) / total_seconds, 6)
                if total_seconds > 0
                else 0.0,
            }
            for stage, seconds in ranked_stages[:RUNTIME_STAGE_SAMPLE_LIMIT]
        ],
    }


def _materialization_summary(materialization: dict[str, Any]) -> dict[str, Any]:
    source_health = materialization.get("source_health") or {}
    freshness = materialization.get("source_transaction_freshness") or {}
    blocked = (materialization.get("latest_blocked_projection_scopes") or {}).get("summary") or {}
    inactive_outputs = materialization.get("inactive_mapping_outputs") or {}
    statuses = {
        str(row.get("status") or "unknown"): int(row.get("mappings") or 0)
        for row in materialization.get("latest_mapping_status") or []
    }
    return {
        "active_data_tables": int(
            (materialization.get("data_tables") or {}).get("active_data_tables") or 0
        ),
        "declared_table_rows": int(
            (materialization.get("data_tables") or {}).get("declared_table_rows") or 0
        ),
        "mapping_statuses": dict(sorted(statuses.items())),
        "active_mappings_scanned": int(source_health.get("active_mappings_scanned") or 0),
        "degraded_mappings": int(source_health.get("degraded_mappings") or 0),
        "unreadable_mappings": int(source_health.get("unreadable_mappings") or 0),
        "unknown_mappings": int(source_health.get("unknown_mappings") or 0),
        "stale_mappings": int(freshness.get("stale_mappings") or 0),
        "never_run_mappings": int(freshness.get("never_run_mappings") or 0),
        "active_source_blocked_write_scopes": int(
            blocked.get("active_source_blocked_write_scopes") or 0
        ),
        "active_entities_from_inactive_mappings": int(
            inactive_outputs.get("active_entities_from_inactive_mappings") or 0
        ),
        "active_relationships_from_inactive_mappings": int(
            inactive_outputs.get("active_relationships_from_inactive_mappings") or 0
        ),
    }


def _entity_projection_summary(entity_projection: dict[str, Any]) -> dict[str, Any]:
    entities_by_type = entity_projection.get("entities_by_type") or []
    claim_rows = entity_projection.get("identifier_claims_by_namespace") or []
    missing_locators = entity_projection.get("missing_identifier_claim_source_locators") or {}
    archived_claims = entity_projection.get("archived_entity_identifier_claims") or {}
    lineage = entity_projection.get("tabular_entity_lineage") or {}
    tabular = entity_projection.get("tabular_contributions") or {}
    return {
        "active_entities": sum(int(row.get("entities") or 0) for row in entities_by_type),
        "entity_types": len(entities_by_type),
        "active_identifier_claims": sum(
            int(row.get("active_claims") or 0) for row in claim_rows
        ),
        "identifier_claim_namespaces": len(claim_rows),
        "missing_identifier_claim_source_locators": int(
            missing_locators.get("missing_source_locator_claims") or 0
        ),
        "unrepairable_identifier_claim_source_locators": int(
            missing_locators.get("unrepairable_claims") or 0
        ),
        "archived_entity_claims": int(archived_claims.get("archived_entity_claims") or 0),
        "revision_uncovered_archived_entity_claims": int(
            archived_claims.get("revision_uncovered_claims") or 0
        ),
        "tabular_entity_contributions": int(tabular.get("entity_contributions") or 0),
        "tabular_relationship_contributions": int(
            tabular.get("relationship_contributions") or 0
        ),
        "tabular_entities_missing_source_lineage": int(
            lineage.get("entities_missing_source_lineage") or 0
        ),
    }


def _resolution_summary(resolution: dict[str, Any]) -> dict[str, Any]:
    active_revision = resolution.get("active_revision") or {}
    latest_run_statuses: dict[str, int] = {}
    for row in resolution.get("latest_runs_by_type") or []:
        status = str(row.get("status") or "unknown")
        latest_run_statuses[status] = latest_run_statuses.get(status, 0) + 1
    contracts_by_strategy = {
        str(row.get("strategy") or "unknown"): int(row.get("contracts") or 0)
        for row in resolution.get("contracts_by_strategy") or []
    }
    actionable = resolution.get("actionable_duplicate_identifier_blocks") or {}
    conflicts = resolution.get("source_data_conflicts") or {}
    invalid_contracts = resolution.get("invalid_contracts") or {}
    revision_rows = resolution.get("active_revision_rows") or {}
    return {
        "active_revision_id": active_revision.get("id"),
        "active_revision_number": active_revision.get("revision_number"),
        "active_revision_status": active_revision.get("status"),
        "membership_count": int(active_revision.get("membership_count") or 0),
        "membership_count_matches_read_model": bool(
            active_revision.get("membership_count_matches_read_model")
        ),
        "active_revision_rows": int(revision_rows.get("active_rows") or 0),
        "active_revision_rows_truncated": bool(
            revision_rows.get("active_revision_rows_truncated")
        ),
        "contracts_by_strategy": dict(sorted(contracts_by_strategy.items())),
        "latest_run_statuses": dict(sorted(latest_run_statuses.items())),
        "entity_types_without_latest_run": len(
            resolution.get("active_entity_types_without_latest_run") or []
        ),
        "invalid_contracts": int(invalid_contracts.get("invalid_contracts") or 0),
        "actionable_duplicate_identifier_blocks": int(
            actionable.get("actionable_blocks") or 0
        ),
        "actionable_duplicate_identifier_entities": int(
            actionable.get("actionable_entities") or 0
        ),
        "cannot_link_conflict_blocks": int(
            conflicts.get("cannot_link_conflict_blocks") or 0
        ),
        "cannot_link_conflict_entities": int(
            conflicts.get("cannot_link_conflict_entities") or 0
        ),
    }


def _relationship_summary(relationships: dict[str, Any]) -> dict[str, Any]:
    totals = relationships.get("totals") or {}
    integrity = relationships.get("integrity") or {}
    contribution_integrity = relationships.get("contribution_integrity") or {}
    support = relationships.get("support_distribution") or {}
    return {
        "relationships": int(totals.get("relationships") or 0),
        "projected_relationships": int(totals.get("projected") or 0),
        "source_asset_bound_relationships": int(totals.get("source_asset_bound") or 0),
        "source_located_relationships": int(totals.get("source_located") or 0),
        "evidence_located_relationships": int(totals.get("evidence_located") or 0),
        "unsupported_edges": int(support.get("unsupported_edges") or 0),
        "supported_edges_missing_evidence_locator": int(
            support.get("supported_edges_missing_evidence_locator") or 0
        ),
        "missing_relationship_contributions": int(
            contribution_integrity.get("missing_relationship_contributions") or 0
        ),
        "unbound_relationship_contributions": int(
            contribution_integrity.get("unbound_contributions") or 0
        ),
        "missing_endpoint_edges": int(integrity.get("missing_endpoint_edges") or 0),
        "archived_endpoint_edges": int(integrity.get("archived_endpoint_edges") or 0),
        "raw_archived_endpoint_edges": int(
            integrity.get("raw_archived_endpoint_edges") or 0
        ),
        "revision_recovered_archived_endpoint_edges": int(
            integrity.get("revision_recovered_archived_endpoint_edges") or 0
        ),
        "revision_recovery_status": integrity.get("revision_recovery_status"),
        "canonical_self_loop_edges": int(integrity.get("canonical_self_loop_edges") or 0),
        "duplicate_canonical_relationship_groups": int(
            integrity.get("duplicate_canonical_relationship_groups") or 0
        ),
        "duplicate_canonical_relationship_edges": int(
            integrity.get("duplicate_canonical_relationship_edges") or 0
        ),
        "endpoint_type_mismatch_edges": int(
            integrity.get("endpoint_type_mismatch_edges") or 0
        ),
        "undefined_relationship_type_edges": int(
            integrity.get("undefined_relationship_type_edges") or 0
        ),
    }


def _semantic_summary(semantic: dict[str, Any]) -> dict[str, Any]:
    summary = semantic.get("semantic_fact_lift_summary") or {}
    support = semantic.get("semantic_fact_lift_support_quality") or {}
    return {
        "configured_lifts": int(summary.get("configured_lifts") or 0),
        "configured_active_mappings": int(summary.get("configured_active_mappings") or 0),
        "relationship_types": int(summary.get("relationship_types") or 0),
        "contributions": int(summary.get("contributions") or 0),
        "edges": int(summary.get("edges") or 0),
        "unbound_contributions": int(summary.get("unbound_contributions") or 0),
        "missing_evidence_locators": int(summary.get("missing_evidence_locators") or 0),
        "missing_evidence_summaries": int(summary.get("missing_evidence_summaries") or 0),
        "edge_materialization_ratio": float(
            summary.get("edge_materialization_ratio") or 0.0
        ),
        "evidence_coverage_ratio": float(summary.get("evidence_coverage_ratio") or 0.0),
        "evidence_summary_coverage_ratio": float(
            summary.get("evidence_summary_coverage_ratio") or 0.0
        ),
        "configured_fact_types_without_outputs": int(
            summary.get("configured_fact_types_without_outputs") or 0
        ),
        "source_defined_lift_opportunity_fact_types": int(
            summary.get("source_defined_lift_opportunity_fact_types") or 0
        ),
        "repeated_evidence_edges": int(support.get("repeated_evidence_edges") or 0),
        "repeated_evidence_support_contributions": int(
            support.get("repeated_evidence_support_contributions") or 0
        ),
    }


def _network_projection_summary(network_projection: dict[str, Any]) -> dict[str, Any]:
    node_totals = ((network_projection.get("node_coverage") or {}).get("totals") or {})
    node_integrity = network_projection.get("node_integrity") or {}
    edge_integrity = network_projection.get("edge_integrity") or {}
    return {
        "status": network_projection.get("status"),
        "projection_id": network_projection.get("projection_id"),
        "active_entity_graph_revision_id": network_projection.get(
            "active_entity_graph_revision_id"
        ),
        "projection_active_entity_graph_revision_id": network_projection.get(
            "projection_active_entity_graph_revision_id"
        ),
        "source_revision_manifest_id": network_projection.get(
            "source_revision_manifest_id"
        ),
        "node_count": int(network_projection.get("node_count") or 0),
        "edge_count": int(network_projection.get("edge_count") or 0),
        "eligible_entities": int(node_totals.get("eligible_entities") or 0),
        "missing_eligible_nodes": int(node_totals.get("missing_eligible_nodes") or 0),
        "projected_excluded_nodes": int(node_totals.get("projected_excluded_nodes") or 0),
        "missing_endpoint_nodes": int(node_integrity.get("missing_endpoint_nodes") or 0),
        "policy_excluded_endpoint_nodes": int(
            node_integrity.get("policy_excluded_endpoint_nodes") or 0
        ),
        "missing_endpoint_edges": int(edge_integrity.get("missing_endpoint_edges") or 0),
        "policy_excluded_endpoint_edges": int(
            edge_integrity.get("policy_excluded_endpoint_edges") or 0
        ),
        "self_loop_edges": int(edge_integrity.get("self_loop_edges") or 0),
    }


__all__ = ["path_audit_summary"]
