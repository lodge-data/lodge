"""Compact summary coverage for ontology path audits."""

from __future__ import annotations

from backend.modules.ontology.e2e_path_audit.summary import path_audit_summary


def test_path_audit_summary_rolls_up_large_project_health_snapshot() -> None:
    summary = path_audit_summary(
        findings=[
            {"severity": "error", "code": "network_projection_not_fresh"},
            {"severity": "warning", "code": "semantic_fact_lift_opportunities"},
            {"severity": "info", "code": "protected_source_data_identifier_conflicts"},
        ],
        stage_timings={
            "resolution": 1.25,
            "relationships": 3.5,
            "entity_projection": 6.0,
            "materialization": 2.0,
            "network_projection": 0.25,
            "semantic_relationship_projection": 0.75,
        },
        materialization={
            "data_tables": {"active_data_tables": 4, "declared_table_rows": 1_000},
            "latest_mapping_status": [
                {"status": "completed", "mappings": 3},
                {"status": "blocked", "mappings": 1},
            ],
            "source_health": {
                "active_mappings_scanned": 4,
                "degraded_mappings": 1,
                "unreadable_mappings": 0,
                "unknown_mappings": 0,
            },
            "source_transaction_freshness": {
                "stale_mappings": 2,
                "never_run_mappings": 1,
            },
            "latest_blocked_projection_scopes": {
                "summary": {"active_source_blocked_write_scopes": 1}
            },
            "inactive_mapping_outputs": {
                "active_entities_from_inactive_mappings": 0,
                "active_relationships_from_inactive_mappings": 2,
            },
        },
        entity_projection={
            "entities_by_type": [
                {"entity_type": "publication", "entities": 10},
                {"entity_type": "author", "entities": 5},
            ],
            "identifier_claims_by_namespace": [
                {"namespace": "doi", "active_claims": 10},
                {"namespace": "orcid", "active_claims": 4},
            ],
            "missing_identifier_claim_source_locators": {
                "missing_source_locator_claims": 2,
                "unrepairable_claims": 1,
            },
            "archived_entity_identifier_claims": {
                "archived_entity_claims": 7,
                "revision_uncovered_claims": 0,
            },
            "tabular_contributions": {
                "entity_contributions": 20,
                "relationship_contributions": 30,
            },
            "tabular_entity_lineage": {"entities_missing_source_lineage": 1},
        },
        resolution={
            "active_revision": {
                "id": "rev-1",
                "revision_number": 4,
                "status": "active",
                "membership_count": 15,
                "membership_count_matches_read_model": True,
            },
            "active_revision_rows": {
                "active_rows": 1,
                "active_revision_rows_truncated": False,
            },
            "contracts_by_strategy": [
                {"strategy": "deterministic_only", "contracts": 2},
                {"strategy": "probabilistic_auto", "contracts": 1},
            ],
            "latest_runs_by_type": [
                {"entity_type_name": "publication", "status": "completed"},
                {"entity_type_name": "author", "status": "failed"},
            ],
            "active_entity_types_without_latest_run": [{"entity_type": "trial"}],
            "invalid_contracts": {"invalid_contracts": 1},
            "actionable_duplicate_identifier_blocks": {
                "actionable_blocks": 2,
                "actionable_entities": 12,
            },
            "source_data_conflicts": {
                "cannot_link_conflict_blocks": 1,
                "cannot_link_conflict_entities": 3,
            },
        },
        relationships={
            "totals": {
                "relationships": 25,
                "projected": 24,
                "source_asset_bound": 23,
                "source_located": 22,
                "evidence_located": 21,
            },
            "support_distribution": {
                "unsupported_edges": 1,
                "supported_edges_missing_evidence_locator": 2,
            },
            "contribution_integrity": {
                "missing_relationship_contributions": 3,
                "unbound_contributions": 4,
            },
            "integrity": {
                "missing_endpoint_edges": 5,
                "archived_endpoint_edges": 6,
                "raw_archived_endpoint_edges": 16,
                "revision_recovered_archived_endpoint_edges": 15,
                "revision_recovery_status": "partially_recovered",
                "canonical_self_loop_edges": 7,
                "endpoint_type_mismatch_edges": 8,
                "undefined_relationship_type_edges": 9,
            },
        },
        semantic={
            "semantic_fact_lift_summary": {
                "configured_lifts": 2,
                "configured_active_mappings": 1,
                "relationship_types": 1,
                "contributions": 20,
                "edges": 18,
                "unbound_contributions": 1,
                "missing_evidence_locators": 2,
                "missing_evidence_summaries": 3,
                "edge_materialization_ratio": 0.9,
                "evidence_coverage_ratio": 0.8,
                "evidence_summary_coverage_ratio": 0.7,
                "configured_fact_types_without_outputs": 1,
                "source_defined_lift_opportunity_fact_types": 2,
            },
            "semantic_fact_lift_support_quality": {
                "repeated_evidence_edges": 3,
                "repeated_evidence_support_contributions": 4,
            },
        },
        network_projection={
            "status": "stale",
            "projection_id": "projection-1",
            "active_entity_graph_revision_id": "rev-1",
            "projection_active_entity_graph_revision_id": "rev-0",
            "source_revision_manifest_id": "rev-0",
            "node_count": 14,
            "edge_count": 13,
            "node_coverage": {
                "totals": {
                    "eligible_entities": 15,
                    "missing_eligible_nodes": 1,
                    "projected_excluded_nodes": 2,
                }
            },
            "node_integrity": {
                "missing_endpoint_nodes": 3,
                "policy_excluded_endpoint_nodes": 4,
            },
            "edge_integrity": {
                "missing_endpoint_edges": 5,
                "policy_excluded_endpoint_edges": 6,
                "self_loop_edges": 7,
            },
        },
    )

    assert summary["findings"] == {
        "total": 3,
        "errors": 1,
        "warnings": 1,
        "info": 1,
        "by_severity": {"error": 1, "info": 1, "warning": 1},
        "by_code": {
            "network_projection_not_fresh": 1,
            "protected_source_data_identifier_conflicts": 1,
            "semantic_fact_lift_opportunities": 1,
        },
    }
    assert summary["runtime"] == {
        "stage_count": 6,
        "total_stage_seconds": 13.75,
        "slowest_stage": "entity_projection",
        "slowest_stage_seconds": 6.0,
        "slowest_stages": [
            {"stage": "entity_projection", "seconds": 6.0, "share": 0.436364},
            {"stage": "relationships", "seconds": 3.5, "share": 0.254545},
            {"stage": "materialization", "seconds": 2.0, "share": 0.145455},
            {"stage": "resolution", "seconds": 1.25, "share": 0.090909},
            {
                "stage": "semantic_relationship_projection",
                "seconds": 0.75,
                "share": 0.054545,
            },
        ],
    }
    assert summary["materialization"]["mapping_statuses"] == {
        "blocked": 1,
        "completed": 3,
    }
    assert summary["entity_projection"]["active_entities"] == 15
    assert summary["entity_projection"]["active_identifier_claims"] == 14
    assert summary["resolution"]["latest_run_statuses"] == {
        "completed": 1,
        "failed": 1,
    }
    assert summary["resolution"]["actionable_duplicate_identifier_entities"] == 12
    assert summary["relationships"]["missing_endpoint_edges"] == 5
    assert summary["relationships"]["raw_archived_endpoint_edges"] == 16
    assert summary["relationships"]["revision_recovered_archived_endpoint_edges"] == 15
    assert summary["relationships"]["revision_recovery_status"] == "partially_recovered"
    assert summary["semantic_relationship_projection"]["evidence_coverage_ratio"] == 0.8
    assert summary["network_projection"] == {
        "status": "stale",
        "projection_id": "projection-1",
        "active_entity_graph_revision_id": "rev-1",
        "projection_active_entity_graph_revision_id": "rev-0",
        "source_revision_manifest_id": "rev-0",
        "node_count": 14,
        "edge_count": 13,
        "eligible_entities": 15,
        "missing_eligible_nodes": 1,
        "projected_excluded_nodes": 2,
        "missing_endpoint_nodes": 3,
        "policy_excluded_endpoint_nodes": 4,
        "missing_endpoint_edges": 5,
        "policy_excluded_endpoint_edges": 6,
        "self_loop_edges": 7,
    }
